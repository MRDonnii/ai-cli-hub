"""Stille vagt: holder øje med hængende opgaver, fejl, pausede køer, planlagte opgaver og konti.

Kører kun på almindelig kode (ingen AI-kald) og rører aldrig noget af sig selv — den giver besked og tilbyder
ét-klik knapper (Prøv igen, Flyt til ledig agent, Send nu, Stop og prøv igen, Kør nu) i Agenter i gang og Siden sidst.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import secrets
import threading
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import accounts, afvist, branch, claude_live, handover, programs, push, resume, scheduler_manager, smart, spoerg, todo, usage_manager, waiting
from app.auth import get_current_user
from app.chat_manager import (
    _ACTIVE_RUNS,
    _RUNNING_PROCS,
    CHAT_LOCK,
    _auto_rows,
    _busy_for,
    _room,
    cancel_and_wait,
    how_it_stands,
    is_running,
    list_chats,
    load_chat,
    save_changes,
)

STALL_S = 480  # 8 min. uden nye skridt eller svar -> muligvis gået i stå
LONG_S = 2700  # en kommando må gerne arbejde længe uden at melde noget, fx en bygning eller en stor prøve
WAIT_REMIND_S = 600  # 10 min. på et spørgsmål til brugeren -> én stille påmindelse
FAILED_WINDOW_S = 86400  # fejlede/afbrudte svar fra det seneste døgn
POLL_S = 30
ACCOUNT_COOLDOWN_S = 6 * 3600

ORDER = {"stalled": 0, "paused": 1, "failed": 2, "schedule": 3, "account": 4}

router = APIRouter()
_task: asyncio.Task[None] | None = None
_notified: dict[str, float] = {}
_beats_lock = threading.Lock()
_beats: dict[str, tuple[str, float]] = {}  # agent -> (det, den sidst sås lave, hvornår det var nyt)
_summary_cache: tuple[float, int] = (-9.0, 0)
SUMMARY_TTL_S = 5.0


def summary_count() -> int:
    """Hurtigt antal aktive vagt-advarsler til topbaren (cachet i 5 sek.)."""
    global _summary_cache
    now = time.monotonic()
    if now - _summary_cache[0] >= SUMMARY_TTL_S:
        _summary_cache = (now, len(alerts()))
    return _summary_cache[1]


def invalidate() -> None:
    global _summary_cache
    _summary_cache = (-9.0, 0)


def _usage_snapshot() -> dict[str, Any]:
    """De senest kendte forbrugstal uden at kalde udbyderne."""
    usage_manager._load()
    if usage_manager._USAGE_CACHE and usage_manager._USAGE_CACHE[1].get("subscriptions"):
        return usage_manager._USAGE_CACHE[1]
    subs = [sub for _, sub in usage_manager._LAST_GOOD.values() if isinstance(sub, dict)]
    return {"subscriptions": subs}


def _agent_label(pid: str) -> str:
    fam = accounts.family(pid)
    return {"claude": "Claude", "codex": "ChatGPT", "agy": "Gemini", "grok": "Grok", "ollama": "Ollama"}.get(fam, pid)


def spare_agent(exclude_provider: str = "", surface: str = "agent", level: str = "mid") -> dict[str, Any] | None:
    """Finder en ledig alternativ udbyder, når brugeren vil flytte en fejlet eller pauset opgave."""
    usage = _usage_snapshot()
    room = _room(usage)
    busy = _busy_for()
    exclude_fam = accounts.family(exclude_provider) if exclude_provider else ""
    rows = [r for r in _auto_rows(level, False, surface) if r["provider"] != exclude_provider]
    # Foretræk en anden udbyder-familie hvis den valgte er ramt af fejl/kvote, ellers en anden konto
    other_fam = [r for r in rows if accounts.family(r["provider"]) != exclude_fam] if exclude_fam else rows
    best = smart.pick(other_fam, room, "", busy) or smart.pick(rows, room, "", busy)
    if not best:
        return None
    left = room(best)
    return {
        "provider": best["provider"],
        "model": best["model"],
        "effort": best["effort"],
        "label": _agent_label(best["provider"]),
        "left": round(left) if left >= 0 else None,
    }


def _sign(chat_id: str, agent: dict[str, Any]) -> str:
    """Det, der ændrer sig, når agenten laver noget."""
    run = (_ACTIVE_RUNS.get(chat_id) or {}) if agent.get("kind") == "main" else {}
    parts = run.get("parts") or []
    return json.dumps([agent.get("say"), agent.get("step"), agent.get("model"), len(parts), sum(len(p.get("steps") or ()) for p in parts),
                       len(str(run.get("partial_text") or "")), str(run.get("thinking") or "")[-60:], run.get("status")], default=str)


def quiet_seconds(agent: dict[str, Any], now: float | None = None, chat_id: str = "") -> int:
    """Hvor længe en agent har stået uden livstegn. 0, hvis den venter på tur, på brugeren eller på sine hjælpere.

    De fleste melder ikke selv, hvornår de sidst lavede noget. Så gælder det, hvornår vagten sidst så noget nyt, og aldrig hvornår svaret begyndte."""
    if agent.get("wait") or agent.get("ask") or agent.get("lead") or agent.get("say") == "Venter på sin hjælper":
        return 0
    ts = now if now is not None else time.time()
    ref = agent.get("at")
    if not isinstance(ref, (int, float)) or ref <= 0:
        key, sign = f"{chat_id}|{agent.get('kind')}|{agent.get('name') or agent.get('role') or ''}|{agent.get('since')}", _sign(chat_id, agent)
        with _beats_lock:
            seen = _beats.get(key)
            if not seen or seen[0] != sign:
                _beats[key] = seen = (sign, ts)
            ref = seen[1]
    return max(0, int(ts - ref))


def mark_stalled(working_chats: list[dict[str, Any]], now: float | None = None) -> list[dict[str, Any]]:
    """Sætter stalled + quiet på agenter, der har været helt stille for længe. Samtalen er først gået i stå, når ingen i den laver noget."""
    ts = now if now is not None else time.time()
    out = []
    for c in working_chats:
        agents = []
        busy = 0
        for a in c.get("agents") or ():
            if a.get("done"):  # en færdig hjælper er hverken i gang eller gået i stå
                agents.append(a)
                continue
            q = quiet_seconds(a, ts, str(c.get("id") or c.get("key") or ""))
            stalled = q >= (LONG_S if a.get("step") else STALL_S)
            busy += not stalled and not a.get("wait") and not a.get("lead") and a.get("say") != "Venter på sin hjælper"
            agents.append({**a, **({"stalled": True, "quiet": q} if stalled else {})})
        stuck = not busy and any(a.get("stalled") for a in agents)
        out.append({**c, "agents": agents if stuck else [{k: v for k, v in a.items() if k not in ("stalled", "quiet")} for a in agents], **({"stalled": True} if stuck else {})})
    with _beats_lock:
        if len(_beats) > 400:  # de ældste er for længst færdige
            for key in sorted(_beats, key=lambda k: _beats[k][1])[:200]:
                _beats.pop(key, None)
    return out


def _fmt_mins(sec: int) -> str:
    m = max(1, sec // 60)
    return f"{m} min." if m < 60 else f"{m // 60} t. {m % 60} min."


def _schedule_failed(status: str) -> bool:
    s = (status or "").strip().lower()
    if not s or s in ("ok", "ikke kørt endnu", "arbejder", "intet nyt") or s.startswith("startet"):
        return False
    return any(w in s for w in ("fejl", "afbrudt", "kunne ikke", "stoppet", "error", "failed", "timeout"))


def _last_user_id(chat: dict[str, Any]) -> str:
    vis = branch.visible(chat)
    return next((str(m.get("id") or "") for m in reversed(vis) if m.get("role") == "user" and m.get("id")), "")


def _actions_for_failed(chat_id: str, provider: str, surface: str) -> list[dict[str, Any]]:
    acts: list[dict[str, Any]] = [{"id": "retry", "label": "Prøv igen", "chat_id": chat_id}]
    if spare := spare_agent(provider, surface):
        acts.append({
            "id": "move_retry",
            "label": f"Flyt til {spare['label']}",
            "chat_id": chat_id,
            "provider": spare["provider"],
            "model": spare["model"],
            "effort": spare["effort"],
        })
    return acts


def alerts(working_chats: list[dict[str, Any]] | None = None, now: float | None = None) -> list[dict[str, Any]]:
    """Samlet liste over alt i hubben, der kræver opmærksomhed: hængere, pausede køer, fejl, planlagte opgaver og konti."""
    ts = now if now is not None else time.time()
    out: list[dict[str, Any]] = []
    seen_chats: set[str] = set()

    # 1. Hængende opgaver (kører, men helt stille i >= STALL_S)
    if working_chats is None:
        from app import working
        working_chats = working.current()  # med de samme sidste linjer som siden Agenter i gang, ellers ser en Claude udenfor ud til at stå stille
    marked = mark_stalled(working_chats, ts)
    for c in marked:
        if not c.get("stalled") or not c.get("id"):
            continue
        cid = str(c["id"])
        seen_chats.add(cid)
        longest = max((int(a.get("quiet") or 0) for a in c.get("agents") or () if a.get("stalled")), default=STALL_S)
        acts: list[dict[str, Any]] = []
        if c.get("stop"):
            acts.append({"id": "restart", "label": "Stop og prøv igen", "chat_id": cid})
            acts.append({"id": "stop", "label": "Stop", "chat_id": cid})
        out.append({
            "key": f"stalled:{cid}",
            "kind": "stalled",
            "chat_id": cid,
            "title": c.get("title") or "Ny samtale",
            "provider": c.get("provider") or "",
            "line": f"Har stået stille i {_fmt_mins(longest)} — måske gået i stå.",
            "at": int(ts - longest),
            "actions": acts,
        })

    # 2. Pausede køer, fejl i kø, samt fejlede/afbrudte svar fra det seneste døgn
    news = push.news()
    for meta in list_chats():
        cid = str(meta.get("id") or "")
        if not cid:
            continue
        if "queue_held" not in meta:  # listen har det med, så samtalerne ikke skal læses igen
            try:
                chat = load_chat(cid)
            except ValueError:
                continue
            if not chat or chat.get("deleted"):
                continue
            meta = {**meta, **how_it_stands(chat), "surface": chat.get("surface") or "agent", "resume": bool(chat.get("resume"))}
        surface = str(meta.get("surface") or "agent")
        held = meta.get("queue_held")
        if held:
            seen_chats.add(cid)
            hold = held.get("hold") or {}
            reason = str(held.get("error") or hold.get("why") or "Køen er sat på pause.")
            limit = hold.get("kind") == "budget"  # venter på loftet og ikke på en konto, så en anden konto hjælper ikke
            prov = str((not limit and hold.get("for")) or held.get("provider") or meta.get("provider") or "")
            acts = [{"id": "send_now", "label": "Send nu", "chat_id": cid, "message_id": str(held.get("id") or "")}]
            if spare := None if limit else spare_agent(prov, surface):
                acts.append({
                    "id": "move_queue",
                    "label": f"Flyt til {spare['label']}",
                    "chat_id": cid,
                    "message_id": str(held.get("id") or ""),
                    "provider": spare["provider"],
                    "model": spare["model"],
                    "effort": spare["effort"],
                })
            out.append({
                "key": f"paused:{cid}:{held.get('id', '')}",
                "kind": "paused",
                "chat_id": cid,
                "title": meta.get("title") or "Ny samtale",
                "provider": prov,
                "line": reason[:160],
                "at": int(held.get("created_at") or meta.get("updated_at") or ts),
                "actions": acts,
            })
            continue

        if cid in seen_chats or is_running(cid) or meta.get("resume"):
            continue
        is_failed = bool(meta.get("last_failed") or meta.get("last_interrupted"))
        unread_failed = bool((news.get(cid) or {}).get("failed"))
        if is_failed or unread_failed:
            at = int(meta.get("last_at") or meta.get("updated_at") or 0)
            if not unread_failed and ts - at > FAILED_WINDOW_S:
                continue
            prov = str(meta.get("last_provider") or meta.get("provider") or "")
            if meta.get("last_interrupted"):
                line = "Svaret blev afbrudt, før det var færdigt."
            else:
                line = str(meta.get("last_content") or "") or "Svaret fejlede."
            out.append({
                "key": f"failed:{cid}:{at}",
                "kind": "failed",
                "chat_id": cid,
                "title": meta.get("title") or "Ny samtale",
                "provider": prov,
                "line": line,
                "at": at or int(ts),
                "actions": _actions_for_failed(cid, prov, surface) if meta.get("last_user_id") else [],
            })

    # 3. Fejlede planlagte opgaver
    try:
        sched = scheduler_manager.get_schedules()
    except Exception:
        sched = {}
    for t in sched.get("tasks") or ():
        if not t.get("enabled") or not _schedule_failed(str(t.get("last_status") or "")):
            continue
        tid = str(t.get("id") or "")
        out.append({
            "key": f"schedule:{tid}:{t.get('last_run_at') or 0}",
            "kind": "schedule",
            "chat_id": str(t.get("last_chat_id") or ""),
            "task_id": tid,
            "title": str(t.get("name") or "Planlagt opgave"),
            "provider": str(t.get("provider") or ""),
            "line": str(t.get("last_status") or "Fejlede ved sidste kørsel.")[:160],
            "at": int(t.get("last_run_at") or ts),
            "actions": [{"id": "run_schedule", "label": "Kør nu", "task_id": tid}],
        })

    # 4. Konti med udløbet login eller brugt kvote (>= 95 %)
    usage = _usage_snapshot()
    shown_ids = {a["id"] for a in accounts.everyone() if accounts.active(a)}
    for sub in usage.get("subscriptions") or ():
        pid = str(sub.get("chat_provider") or sub.get("id") or "")
        if not pid or (shown_ids and pid not in shown_ids):
            continue
        status = str(sub.get("status") or "")
        name = str(sub.get("name") or _agent_label(pid))
        if status == "expired":
            out.append({
                "key": f"account:expired:{pid}",
                "kind": "account",
                "provider": pid,
                "title": name,
                "line": "Login er udløbet. Log ind igen under Konti.",
                "at": int(ts),
                "actions": [{"id": "open_accounts", "label": "Åbn Konti"}],
            })
        elif status == "ok":
            every = list(sub.get("windows") or ())
            windows = [w for w in every if not w.get("model")] or every  # nogle konti har kun forbrug pr. model
            if windows and all(float(w.get("used_percent") or 0) >= smart.FULL for w in windows):
                out.append({
                    "key": f"account:full:{pid}",
                    "kind": "account",
                    "provider": pid,
                    "title": name,
                    "line": "Kvoten er opbrugt lige nu.",
                    "at": int(ts),
                    "actions": [{"id": "open_usage", "label": "Se forbrug"}],
                })

    out.sort(key=lambda r: (ORDER.get(r["kind"], 9), -int(r.get("at") or 0)))
    return out


class ActionBody(BaseModel):
    action: Literal["stop", "restart", "retry", "move_retry", "send_now", "move_queue", "run_schedule"]
    chat_id: str = ""
    message_id: str = ""
    task_id: str = ""
    provider: str = ""
    model: str = ""
    effort: str = ""


async def _stop_chat(chat_id: str) -> bool:
    live = claude_live.live_of(chat_id)
    proc = _RUNNING_PROCS.get(chat_id)
    pid = getattr(proc, "pid", 0) if proc else 0
    stopped = False
    if (load_chat(chat_id) or {}).get("resume"):
        resume.drop(chat_id)
        stopped = True
    if live and live.background:
        live.stop_background()
        stopped = True
    if is_running(chat_id):
        stopped = await cancel_and_wait(chat_id) or stopped
    elif live and (not live.idle.is_set() or spoerg.waiting(chat_id)):
        await claude_live.stop_current(chat_id)
        stopped = True
    if pid and (ending := programs._ending.get(pid)):
        with contextlib.suppress(asyncio.TimeoutError, Exception):
            await asyncio.wait_for(asyncio.shield(ending), timeout=programs.GRACE_S + 2)
    return stopped


def _queue_retry(chat_id: str, provider: str = "", model: str = "", effort: str = "") -> None:
    chat = load_chat(chat_id)
    if not chat or chat.get("deleted"):
        raise HTTPException(status_code=404, detail="Samtalen findes ikke")
    qid = _last_user_id(chat)
    if not qid:
        raise HTTPException(status_code=400, detail="Ingen besked at prøve igen")
    body: dict[str, Any] = {
        "prompt": "",
        "provider": provider or str(chat.get("provider") or ""),
        "model": model if provider else str(chat.get("model") or ""),
        "effort": effort if provider else str(chat.get("effort") or "medium"),
        "mode": str(chat.get("mode") or "auto"),
        "surface": str(chat.get("surface") or "agent"),
        "cwd": str(chat.get("cwd") or ""),
        "variant": {"of": qid, "alt": f"vagt-{secrets.token_hex(3)}", "kind": "retry"},
        "message_id": f"vagt-{secrets.token_hex(6)}",
    }
    waiting.add(chat_id, body, first=True)
    push.seen(chat_id)
    waiting.wake()


@router.get("/api/watch")
async def api_watch(_user: str = Depends(get_current_user)):
    items = await asyncio.to_thread(alerts)
    from app import overblik

    due, need = await asyncio.to_thread(lambda: (todo.due_count(), todo.need_count()))
    return {"alerts": items, "n": len(items), "due": due, "need": need + overblik.waiting_count()}


@router.post("/api/watch/action")
async def api_watch_action(body: ActionBody, _user: str = Depends(get_current_user)):
    invalidate()
    if body.action == "stop":
        if not body.chat_id:
            raise HTTPException(status_code=400, detail="Mangler samtale")
        await _stop_chat(body.chat_id)
        return {"ok": True, "message": "Stoppet"}

    if body.action == "restart":
        if not body.chat_id:
            raise HTTPException(status_code=400, detail="Mangler samtale")
        await _stop_chat(body.chat_id)
        await asyncio.to_thread(_queue_retry, body.chat_id)
        return {"ok": True, "message": "Stoppet og sat i gang igen"}

    if body.action == "retry":
        if not body.chat_id:
            raise HTTPException(status_code=400, detail="Mangler samtale")
        await asyncio.to_thread(_queue_retry, body.chat_id)
        return {"ok": True, "message": "Prøver igen"}

    if body.action == "move_retry":
        if not body.chat_id or not body.provider:
            raise HTTPException(status_code=400, detail="Mangler samtale eller agent")
        await asyncio.to_thread(_queue_retry, body.chat_id, body.provider, body.model, body.effort)
        return {"ok": True, "message": f"Flyttet til {_agent_label(body.provider)}"}

    if body.action == "send_now":
        if not body.chat_id or not body.message_id:
            raise HTTPException(status_code=400, detail="Mangler besked i kø")
        try:
            ok = await waiting.send_now(body.chat_id, body.message_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not ok:
            raise HTTPException(status_code=404, detail="Beskeden ligger ikke længere i køen")
        return {"ok": True, "message": "Sendes nu"}

    if body.action == "move_queue":
        if not body.chat_id or not body.message_id or not body.provider:
            raise HTTPException(status_code=400, detail="Mangler besked eller agent")
        moved = waiting.move(body.chat_id, body.message_id, body.provider, body.model, body.effort)
        if moved is None:
            # Elementet havde måske en fejl uden hold-mærke: opdatér det direkte og send igen
            with CHAT_LOCK:
                chat = load_chat(body.chat_id) or {}
                line = list(chat.get("queue") or [])
                if not any(q.get("id") == body.message_id for q in line):
                    raise HTTPException(status_code=404, detail="Beskeden ligger ikke længere i køen")
                line = [
                    {**afvist.without(q), "provider": body.provider, "model": body.model, "effort": body.effort}
                    if q.get("id") == body.message_id
                    else q
                    for q in line
                ]
                save_changes(body.chat_id, {"queue": line})
            waiting.wake()
        return {"ok": True, "message": f"Køen er flyttet til {_agent_label(body.provider)}"}

    if body.action == "run_schedule":
        if not body.task_id:
            raise HTTPException(status_code=400, detail="Mangler opgave")
        try:
            res = await scheduler_manager.run_task_now(body.task_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True, "message": "Opgaven er startet", "chat_id": res.get("chat_id", "")}

    raise HTTPException(status_code=400, detail="Ukendt handling")


def _topic(key: str) -> str:
    """Hver hændelse har sit eget mærke, ellers afløser beskeden om én samtale den om en anden."""
    return "watch-" + hashlib.md5(key.encode()).hexdigest()[:16]


async def check_once(now: float | None = None) -> int:
    """Én runde i baggrundsvagten: sender højst én rolig besked pr. ny hændelse. Rører intet selv."""
    ts = now if now is not None else time.time()
    items = await asyncio.to_thread(alerts, None, ts)
    active_keys: set[str] = set()
    sent = 0

    for item in items:
        kind = item["kind"]
        key = item["key"]
        if kind not in ("stalled", "paused", "account"):
            continue
        if kind == "account" and not key.startswith("account:expired:"):
            continue
        active_keys.add(key)
        prev = _notified.get(key)
        cooldown = ACCOUNT_COOLDOWN_S if kind == "account" else 3600
        if prev is not None and ts - prev < cooldown:
            continue
        _notified[key] = ts
        link = f"/?samtale={item['chat_id']}" if item.get("chat_id") else ""
        await push.tell(f"Opsyn · {item['title']}", item["line"], topic=_topic(key), link=link)
        sent += 1

    # Påmind én gang, hvis en agent har ventet længe på svar/godkendelse fra brugeren
    for cid in spoerg.waiting_chats():
        asks = spoerg.view(cid)
        if not asks:
            continue
        ask = asks[0]
        asked_at = int(ask.get("at") or 0)
        if not asked_at or ts - asked_at < WAIT_REMIND_S:
            continue
        key = f"ask:{cid}:{ask.get('id', asked_at)}"
        active_keys.add(key)
        if key in _notified:
            continue
        _notified[key] = ts
        chat = await asyncio.to_thread(load_chat, cid) or {}
        title = str(chat.get("title") or "Samtale")
        await push.tell(f"Opsyn · {title}", "Venter stadig på dit svar.", topic=_topic(key), link=f"/?samtale={cid}")
        sent += 1

    # Ryd gamle nøgler, når problemet er løst
    for old in list(_notified):
        if old not in active_keys and ts - _notified[old] > 300:
            _notified.pop(old, None)
    return sent


async def _loop() -> None:
    while True:
        await asyncio.sleep(POLL_S)
        if not handover.is_active():
            continue
        try:
            await check_once()
        except Exception as exc:
            print(f"[AI-CLI-Hub] Vagt-tjek fejlede: {exc!r}", flush=True)
        try:  # for sig, så en fejl i opsynet ikke holder påmindelserne tilbage
            await todo.tick()
        except Exception as exc:
            print(f"[AI-CLI-Hub] Påmindelserne fejlede: {exc!r}", flush=True)
        try:
            from app import overblik

            await overblik.refresh_waiting()
        except Exception as exc:
            print(f"[AI-CLI-Hub] Puls kunne ikke tælle det, der venter: {exc!r}", flush=True)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())


async def stop() -> None:
    global _task
    if _task and not _task.done():
        _task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _task
    _task = None
