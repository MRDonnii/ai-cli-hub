"""Spørg alle: ét spørgsmål til flere agenter på samme tid.

Hver agent svarer i sin egen skjulte samtale i Chat-tilstand, så ingen af dem kan røre filer eller systemer. Svarene lægges
ved spørgsmålet som flere svar på det samme (`alt_of`/`alt`, se branch.py). `panels` i samtalen husker for hvert spørgsmål,
hvem der var med, og hvordan det gik, også hvis hubben genstarter midt i det hele.
"""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from collections.abc import AsyncGenerator
from typing import Any

from app import branch, filer, handover, plain_text, push, side
from app import chat_manager as chats

Row = dict[str, Any]
MAX_AGENTS = 6
_BORN = int(time.time())
_CODE = r"(?:api\s+error|https?(?:/[\d.]+)?|status(?:[\s_]code)?|error(?:[\s_]code)?|code|request\s+rejected)[\"':=\s(]*"  # et tal alene kan være hvad som helst
_REASONS = (
    (r"\b(?:usage|rate|5-?hour|7-?day|weekly|daily|monthly|session)[\s_-]*limit|\bquota\b|quota_|hit your (?:[\w.-]+ ){0,3}limit|too many requests|resource.?exhausted|credit balance|out of (?:usage )?credits"
     rf"|{_CODE}429\b|\b429\s+(?:too many|rate|limit|resource)", "Forbruget er brugt op"),
    (rf"\boverloaded|\b(?:at|no|out of|over|insufficient)\s+capacity\b|\bcapacity\s+(?:exceeded|exhausted|reached)\b|\bservice\s+unavailable\b|{_CODE}(?:503|529)\b|\b(?:503|529)\s+(?:overloaded|service)", "Har for travlt lige nu"),
    (r"run /login|\b(?:log|sign)(?:ged)?[\s-]*in(?:to)?\s+(?:again|required|first)\b|\bskal logges ind\b|\bikke logget ind\b|\bnot (?:logged|signed) in|\b(?:session|token|credentials?|login) (?:has |have |is |was )?(?:expired|invalid|already used|revoked)"
     r"|\b(?:invalid|missing|expired) (?:api[\s_-]?key|credentials?|bearer|auth(?:entication)?[\s_]token)|\bauthentication[\s_](?:failed|required|error)|\bfailed to authenticate|\bplease (?:log|sign) in\b"
     rf"|{_CODE}401\b|\b401\s+unauthori[sz]ed", "Skal logges ind igen"),
    (r"ikke installeret", "Er ikke installeret"),
)


def turn(chat_id: str, prompt: str, panel: list[str] | None = None, **rest: Any) -> AsyncGenerator[str, None]:
    """Et almindeligt svar, eller et fra hver, når der er valgt flere."""
    if chat := chats.load_chat(chat_id):
        settle(chat)  # ellers mangler de svar, der nåede at komme før en genstart
    if panel and not rest.get("variant"):
        rest.pop("variant", None)
        return stream(chat_id, prompt, panel, **rest)
    return chats.stream_chat_turn(chat_id, prompt, **rest)


def _members(panel: list[str], provider: str, model: str, effort: str) -> list[Row]:
    """Dem, der er logget ind. Samtalens egen agent står først og svarer med den model, der er valgt."""
    known = {p["id"]: p for p in chats.get_model_catalog()["providers"] if p.get("connected") and p["id"] != "auto"}
    ids = [p for p in dict.fromkeys(panel) if p in known]
    ids.sort(key=lambda p: p != provider)
    return [{
        "alt": f"r{i}-{secrets.token_hex(4)}", "provider": p, "name": known[p].get("chat_name") or known[p]["name"], "state": "run",
        "model": model if p == provider and model else known[p].get("default_model") or "",
        "effort": effort if p == provider and effort else known[p].get("default_effort") or "",
    } for i, p in enumerate(ids[:MAX_AGENTS])]


def _error(kind: str, message: str) -> str:
    return f"data: {json.dumps({'type': 'error', 'code': kind, 'message': message})}\n\n"


async def stream(
    chat_id: str, raw_prompt: str, panel: list[str], provider: str | None = None, model: str | None = None, effort: str | None = None,
    mode: str | None = None, cwd: str | None = None, skill_ids: list[str] | None = None, attachments: list[dict[str, Any]] | None = None,
    surface: str | None = None, message_id: str | None = None, pick: dict[str, Any] | None = None, from_queue: bool = False,
    spoken: bool | None = False, ultracode: str | None = None, guest: str | None = None,
) -> AsyncGenerator[str, None]:
    await asyncio.to_thread(chats.get_model_catalog)  # herfra ventes der ikke på noget, før det hele er sat i gang
    chat = chats.load_chat(chat_id)
    if not chat:
        yield _error("gone", "Chat findes ikke")
        return
    if message_id and message_id in (chat.get("received_ids") or []):
        yield f"data: {json.dumps({'type': 'received'})}\n\n"
        return
    if handover.resting():
        yield _error("busy", "Hubben er ved at genstarte")
        return
    if chats.is_running(chat_id):
        yield _error("busy", "Der kører allerede et svar i denne chat")
        return
    own = provider or chat.get("provider", "")
    rows = _members(panel, own, model if model is not None else chat.get("model", ""), effort or chat.get("effort", ""))
    if len(rows) < 2:
        yield _error("refused", "Der skal være mindst to agenter, der er logget ind")
        return

    try:
        skills = chats.resolve_skills_for_prompt(raw_prompt, skill_ids)[1]
    except filer.FilFejl as exc:
        yield _error("refused", str(exc))
        return

    now = int(time.time())
    question = {
        "id": secrets.token_hex(4), "mid": message_id or "", "role": "user", "content": raw_prompt.strip(), "attachments": attachments or [],
        "skills": [{k: s[k] for k in ("id", "slug", "name")} for s in skills],
        "provider": own, "model": model or "", "effort": effort or "", "mode": mode or "", "surface": surface or chat.get("surface", "agent"), "created_at": now,
        **({"guest": guest} if guest else {}),
    }
    branch.follow(chat, pick)
    history = branch.plain(branch.visible(chat))
    for row in rows:
        try:
            tmp = chats.create_chat(title="Spørg alle", cwd=cwd or chat.get("cwd"), provider=row["provider"], model=row["model"], mode="plan", project_id=chat.get("project_id", ""), surface="chat")["id"]
            chats.save_changes(tmp, {"no_app": True, "sync_hidden": True, "panel_of": chat_id, "panel_from": len(history), "messages": history})
            row["run"] = tmp
        except OSError as exc:
            row.update(state="failed", error="Kunne ikke startes", detail=str(exc))
    changes: dict[str, Any] = {k: v for k, v in (("provider", own), ("model", model), ("effort", effort), ("mode", mode), ("cwd", cwd), ("surface", surface)) if v}
    if ultracode is not None:  # bruges ikke her, men skal gælde for den næste besked
        changes.update(ultracode=chats.claude_live.size_of(ultracode) or False, ultracode_at=now)
    changes["updated_at"] = now
    if not chat["messages"] and chat.get("title") in ("", "Ny opgave"):
        changes["title"] = (question["content"].splitlines() or [plain_text.named(attachments)])[0][:56].strip() or "Ny opgave"

    def place(fresh: dict[str, Any]) -> None:
        changes.update(branch.follow(fresh, pick))
        fresh["messages"].append(question)
        changes["panels"] = {**(fresh.get("panels") or {}), question["id"]: {"state": "running", "own": rows[0]["provider"], "started_at": now, "agents": [dict(r) for r in rows]}}

    run: dict[str, Any] = {
        "provider": own, "model": model or "", "effort": effort or "", "mode": "plan", "surface": "chat", "started_at": time.time(), "status": _status(rows),
        "thinking": "", "phases": [], "tasks": [], "partial_text": "", "parts": [], "panel": {"of": question["id"], "agents": rows}, "guest": guest or "",
    }
    with chats.CHAT_LOCK:  # under ét, så settle aldrig ser spørgsmålet, før det er i gang
        saved, gone = chats.receive(chat_id, message_id, from_queue, changes, place)
        if not gone:
            chats._ACTIVE_RUNS[chat_id] = run
    if gone:
        _forget(rows)
        yield chats.refusal(gone)
        return
    sub_q: asyncio.Queue[str | None] = asyncio.Queue()
    chats._RUN_SUBSCRIBERS.setdefault(chat_id, []).append(sub_q)

    async def _work() -> None:
        watcher = asyncio.create_task(chats.watch_panel(chat_id))
        stopped = False
        try:
            await asyncio.sleep(0)  # så opgaven altid er skrevet ned, før den kan nå at blive færdig
            await asyncio.gather(*(_one(chat_id, question, row, run, attachments or [], skill_ids, spoken) for row in rows if row["state"] == "run"))
        except asyncio.CancelledError:
            stopped = True
            raise
        finally:
            watcher.cancel()
            try:
                msg, done = _finish(chat_id, question["id"], rows, stopped)
                chats._tell(chat_id, {"type": "done", "message": msg, "title": done.get("title")})
                if msg and not stopped and not run.get("closing") and not run.get("guest"):
                    push.answer_done(chat_id, done["title"], msg, failed=not any(r["state"] == "done" for r in rows))
                elif msg and run.get("closing") and not run.get("guest"):
                    push.mark(chat_id, failed=True)
            except (OSError, ValueError) as exc:
                print(f"[AI-CLI-Hub] Svarene kunne ikke samles: {exc!r}", flush=True)
            chats._ACTIVE_RUNS.pop(chat_id, None)
            chats._RUN_TASKS.pop(chat_id, None)
            for q in chats._RUN_SUBSCRIBERS.pop(chat_id, []):
                q.put_nowait(None)

    chats._RUN_TASKS[chat_id] = asyncio.Task(_work(), loop=asyncio.get_running_loop(), eager_start=True)  # ryddes op, også når den stoppes med det samme
    yield f"data: {json.dumps({'type': 'start', 'provider': own, 'title': saved.get('title')})}\n\n"
    yield f"data: {json.dumps({'type': 'panel', 'panel': run['panel'], 'status': run['status']})}\n\n"
    async for chunk in chats._listen(chat_id, sub_q):
        yield chunk


def _status(rows: list[Row]) -> str:
    left = [r["name"] for r in rows if r["state"] == "run"]
    if len(left) == len(rows) or not left:
        return f"{len(rows)} agenter arbejder på det" if left else "Lægger svarene sammen"
    return f"Venter på {' og '.join(filter(None, (', '.join(left[:-1]), left[-1])))}"


async def _one(chat_id: str, question: dict[str, Any], row: Row, run: dict[str, Any], attachments: list[dict[str, Any]], skill_ids: list[str] | None, spoken: bool | None) -> None:
    """Én agents svar. En fejl her må aldrig stoppe de andre."""
    t0, tmp, problem = time.time(), row["run"], ""
    try:
        files = await asyncio.to_thread(branch.lend, attachments, chats.UPLOADS_DIR / tmp, chats.UPLOADS_DIR / chat_id)
        async for chunk in chats.stream_chat_turn(
            tmp, question["content"], provider=row["provider"], model=row["model"], effort=row["effort"] or None, mode="plan", surface="chat", skill_ids=skill_ids, attachments=files, spoken=spoken, guest=question.get("guest") or run.get("guest") or None,
        ):
            if '"type": "error"' in chunk:
                problem = str(json.loads(chunk.strip()[5:]).get("message") or "")
    except asyncio.CancelledError:
        await chats.cancel_and_wait(tmp)  # det halve svar kommer med
        problem = "stop"
    except Exception as exc:
        problem = str(exc) or repr(exc)
    row["ms"] = int((time.time() - t0) * 1000)
    try:
        _collect(chat_id, question["id"], row, problem, bool(run.get("closing")))
    except (OSError, ValueError) as exc:
        row.update(state="failed", error="Svaret kunne ikke gemmes", detail=str(exc))
    run["status"] = _status(run["panel"]["agents"])
    chats.tell_panel(chat_id)


def _cut(msg: dict[str, Any]) -> Row | None:
    """Er svaret kun halvt, står det på linjen, men teksten kan stadig læses."""
    return {"state": "failed", "error": "Blev afbrudt"} if msg.get("interrupted") else {"state": "stopped", "error": "Stoppet"} if msg.get("stopped") else None


def _collect(chat_id: str, of: str, row: Row, problem: str = "", cut: bool = False) -> None:
    """Henter svaret fra den skjulte samtale og lægger det ved spørgsmålet. Ellers får linjen at vide, hvorfor der ikke kom noget."""
    tmp = chats.load_chat(row.get("run") or "0") or {}
    msg = next((m for m in reversed((tmp.get("messages") or [])[tmp.get("panel_from", 0):]) if m["role"] == "assistant"), {})
    text = str(msg.get("content") or "")
    said = text.replace("*Stoppet.*", "").replace(chats.CUT_OFF, "").strip()
    whole = said and not msg.get("failed") and not said.startswith("Der kom intet svar.")
    raw = next((p["raw"] for p in reversed(msg.get("parts") or []) if p.get("raw")), "")  # udbyderens egne ord om, hvorfor det gik galt
    half = _cut(msg)
    row.pop("now", None)
    row.pop("step", None)
    if whole:
        row.update(half or {"state": "done", "text": said})
        _put(chat_id, of, {**branch.plain([msg])[0], "sid": "", "alt_of": of, "alt": row["alt"]})
    elif half:
        row.update(half)
    elif cut:
        row.update(state="failed", error="Blev afbrudt")
    elif problem == "stop":
        row.update(state="stopped", error="Stoppet")
    else:
        if msg.get("failed") and text.partition("⚠️ ")[0].strip():  # det, den nåede at skrive, kan stadig læses
            _put(chat_id, of, {**branch.plain([msg])[0], "sid": "", "alt_of": of, "alt": row["alt"]})
        why = raw or re.sub(r"```", "", text.partition("⚠️ ")[2] or problem).strip()
        found = next((words for pattern, words in _REASONS if re.search(pattern, why, re.I)), "Kunne ikke svare" if why else "Gav intet svar")
        row.update(state="failed", error=found, detail=why[-300:])


def _put(chat_id: str, of: str, msg: dict[str, Any]) -> None:
    """Svarene ligger lige efter spørgsmålet i den rækkefølge, agenterne har på listen."""
    with chats.CHAT_LOCK:
        chat = chats.load_chat(chat_id)
        if not chat:
            return
        order = [a["alt"] for a in chat["panels"][of]["agents"]]
        mine = sorted([*(m for m in chat["messages"] if m.get("alt") in order and m["alt"] != msg["alt"]), msg], key=lambda m: order.index(m["alt"]))
        rest = [m for m in chat["messages"] if m.get("alt") not in order]
        at = next((i for i, m in enumerate(rest) if m.get("id") == of), len(rest) - 1) + 1
        chats.save_changes(chat_id, {"messages": [*rest[:at], *mine, *rest[at:]]})


def _finish(chat_id: str, of: str, rows: list[Row], stopped: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Det første færdige svar bliver det, der vises, og samtalen fortsætter fra. Er ingen blevet færdige, så det første halve."""
    for row in rows:
        if row["state"] == "run":
            row.update(state="stopped", error="Stoppet")
    have = {m.get("alt") for m in (chats.load_chat(chat_id) or {}).get("messages", [])}
    first = next((r for r in rows if r["state"] == "done"), None) or next((r for r in rows if r["alt"] in have), None)
    if not first:
        _put(chat_id, of, {
            "id": secrets.token_hex(4), "role": "assistant", "provider": rows[0]["provider"], "model": rows[0]["model"], "surface": "chat", "sid": "", "alt_of": of, "alt": rows[0]["alt"],
            "content": "*Stoppet.*" if stopped else "⚠️ Ingen af agenterne kunne svare.", "created_at": int(time.time()), **({"stopped": True} if stopped else {"failed": True}),
        })
    shown = first or rows[0]
    with chats.CHAT_LOCK:
        chat = chats.load_chat(chat_id)
        if chat:
            kept = [{k: v for k, v in r.items() if k not in ("run", "text", "now", "step")} for r in rows]
            chat = chats.save_changes(chat_id, {
                "panels": {**(chat.get("panels") or {}), of: {**chat["panels"][of], "state": "done", "agents": kept}},
                "picks": {**(chat.get("picks") or {}), of: shown["alt"]}, "last_provider": shown["provider"], "last_surface": "chat",
                "updated_at": int(time.time()), "rev": int(chat.get("rev") or 0) + 1,
            })
    _forget(rows)
    return next((m for m in (chat or {}).get("messages", []) if m.get("alt") == shown["alt"]), {}), chat or {}


def _forget(rows: list[Row]) -> None:
    for row in rows:
        if row.get("run"):
            branch.forget(row["run"])


def forget(chat: dict[str, Any]) -> None:
    """Samtalen slettes helt, og så skal de skjulte samtaler fra et afbrudt spørgsmål også væk."""
    for panel in (chat.get("panels") or {}).values():
        _forget(panel["agents"])


def settle(chat: dict[str, Any]) -> dict[str, Any]:
    """Genstartede hubben midt i det hele, samles det, der nåede at komme."""
    def left(c: dict[str, Any]) -> dict[str, Any]:
        return {of: p for of, p in (c.get("panels") or {}).items() if p.get("state") == "running"}

    if not left(chat) or not handover.is_active():
        return chat
    with chats.CHAT_LOCK:  # to enheder kan spørge på samme tid
        chat = chats.load_chat(chat["id"]) or chat
        if chats.is_running(chat["id"]):
            return chat
        for of, p in left(chat).items():
            have = {m.get("alt"): m for m in chat["messages"]}
            for row in p["agents"]:
                if row["alt"] in have:
                    row.update(_cut(have[row["alt"]]) or {"state": "done"})
                elif row["state"] == "run":
                    chats._save_draft(row["run"])
                    _collect(chat["id"], of, row, cut=True)
            _finish(chat["id"], of, p["agents"])
        return chats.load_chat(chat["id"]) or chat


def tidy() -> None:
    """Samler det, en genstart afbrød, og fjerner skjulte samtaler, som ingen skal bruge mere."""
    if not handover.is_active():
        return
    side.tidy()
    for path in list(chats.CHATS_DIR.glob("*.json")):
        try:
            text = path.read_text(encoding="utf-8")
            tmp = json.loads(text) if '"panel_of": "' in text or '"part_of": "' in text else {}
            parent = tmp.get("panel_of") or tmp.get("part_of")
            if not parent or tmp["created_at"] >= _BORN:  # de nyeste er denne udgaves egne
                continue
            if chat := chats.load_chat(parent):
                settle(chat)
            if not chats.is_running(parent) and not chats.is_running(tmp["id"]):
                branch.forget(tmp["id"])
        except FileNotFoundError:  # samlet sammen med de andre
            pass
        except Exception as exc:  # en ødelagt fil må aldrig holde hubben fra at starte
            print(f"[AI-CLI-Hub] En skjult samtale kunne ikke ryddes op: {exc!r}", flush=True)
