"""Alle agenter, der arbejder lige nu, på tværs af samtalerne. Kun det, hubben selv ved, eller som Claude selv melder.

Listen bygges af det, der i forvejen ligger i hukommelsen, og deles af alle åbne sider. Der læses kun i en samtales fil,
når den kører uden for hubben, og der er kommet nyt i den.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app import accounts, agy_helpers, claude_live, flow, handover, resume, side, spoerg, styring, watch
from app.auth import get_current_user
from app.chat_manager import _ACTIVE_RUNS, RUN_HELPERS, budget_status, cancel_and_wait, is_running, list_chats, list_row, load_chat, run_line, set_budget_limit

router = APIRouter()
FRESH_S = 1.0
TAIL = 128 * 1024

_lock = threading.Lock()
_reading = threading.Lock()  # flere åbne sider spørger på samme tid
_made: tuple[float, list[dict[str, Any]]] = (-9.0, [])
_paths: dict[str, Path] = {}
_tails: dict[str, tuple[int, dict[str, Any]]] = {}


def _helpers(chat_id: str) -> list[dict[str, Any]]:
    live = claude_live.live_of(chat_id)
    out = []
    for own, stop in ((RUN_HELPERS.get(chat_id), False), (live.helpers if live else None, True)):
        for h in own.list() if own else ():
            crew = list(h["crew"].values())
            out.append({"kind": "helper", "name": h["name"], "model": h["model"], "since": h["since"], "step": h["step"], "at": h["at"], "about": h["about"],
                        # Et hold tæller ikke selv med, når dets agenter står for sig
                        **({"lead": True, "step": None, "say": "Styrer 1 agent" if len(crew) == 1 else f"Styrer {len(crew)} agenter"} if crew else {}),
                        **({"task": h["task"], "helper_id": h["task"], "can_stop": True} if stop and h["task"] else {"can_stop": False})})
            out.extend({"kind": "helper", **a} for a in crew)
    return out


def _agy_sids(chat_id: str, provider: str) -> list[str]:
    """Session-ID'er der faktisk tilhører den givne Gemini-konto — uden dubletter eller andre udbyderes ID'er."""
    row = list_row(chat_id)
    ps = row.get("provider_sessions")
    if isinstance(ps, dict):
        raw: list[str] = []
        if sid := ps.get(provider):
            raw.append(str(sid))
        cs = row.get("chat_sessions")
        if isinstance(cs, dict) and (csid := cs.get(provider)):
            raw.append(str(csid))
        imp = str(row.get("imported_uid") or "")
        if imp.startswith(f"{provider}:"):
            raw.append(imp.split(":", 1)[1])
        return list(dict.fromkeys(s for s in raw if s))
    # Fallback for gamle/mockede list_row-entries uden provider_sessions
    return list(dict.fromkeys(str(s) for s in (row.get("sids") or ()) if s))


def _gemini(chat_id: str, run: dict[str, Any], since: float) -> list[dict[str, Any]]:
    """De hjælpere, et Gemini-svar selv har sat i gang (deduplikeret pr. faktisk konto)."""
    provider = str(run.get("provider") or "")
    if not accounts.is_agy(provider):
        return []
    out: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for sid in _agy_sids(chat_id, provider):
        for h in agy_helpers.rows(provider, sid, since):
            key = h.get("helper_id") or h.get("id") or (h.get("name"), h.get("since"))
            if key in seen:
                continue
            seen.add(key)
            out.append(h)
    return out


def stop_helper(chat_id: str, helper_id: str) -> dict[str, Any]:
    """Stopper én hjælper: en fra en anden udbyder, en af Claudes eller en af Geminis. Skal kaldes fra hubbens egen løkke."""
    global _made
    reason = ""
    if helper_id.startswith(("s:", "p:")):
        ok = side.stop(chat_id, helper_id)
    elif helper_id.startswith("g:"):
        provider = helper_id.split(":", 2)[1]
        tried = [agy_helpers.stop_helper(provider, sid, helper_id) for sid in _agy_sids(chat_id, provider)] if accounts.is_agy(provider) else []
        ok = any(r["ok"] for r in tried)
        reason = next((r["reason"] for r in tried if "ikke" in r["reason"]), "")
    else:
        live = claude_live.live_of(chat_id)
        ok = bool(live and helper_id and any(h["task"] == helper_id for h in live.helpers.list()))
        if ok:
            live.ask("hjaelper", {"subtype": "stop_task", "task_id": helper_id})
    if ok:
        _made = (-9.0, [])
    return {"ok": ok, "reason": "" if ok else reason or "Den er allerede færdig"}


def _agents(chat_id: str, run: dict[str, Any]) -> list[dict[str, Any]]:
    """Dem, der arbejder på et svar, hubben selv har i gang."""
    out: list[dict[str, Any]] = []
    for row in (run.get("panel") or {}).get("agents") or ():
        own = _ACTIVE_RUNS.get(row.get("run") or "")
        base = {"kind": "member", "provider": row.get("provider", ""), "role": row.get("role") or ""}
        if row["state"] == "wait":
            out.append({**base, "wait": True})
        elif row["state"] == "run":
            now = run_line(own) if own else {"say": "Går i gang"}
            out.append({**base, "model": (own or row).get("used") or (own or row).get("model") or "", "since": (own or run)["started_at"], **now})
            out.extend(_helpers(row.get("run") or ""))
    if all(a.get("wait") for a in out):
        out.insert(0, {"kind": "main", "provider": run.get("provider", ""), "model": run.get("used") or run.get("model", ""), "since": run["started_at"], **run_line(run)})
    helpers = _helpers(chat_id) or _gemini(chat_id, run, run["started_at"])
    if not helpers:  # de andre agenter melder ikke selv om deres hjælpere, men trinnet står åbent imens
        helpers = [{"kind": "helper", "name": s["label"], "model": "", "since": s.get("at"), "say": s.get("now") or ""}
                   for p in list(run.get("parts") or ()) for s in list(p.get("steps") or ()) if s["kind"] == "agent" and not s.get("done")]
    return out + helpers


def _hub_started(pid: int) -> bool:
    """Er programmet startet af hubben selv eller af en af dens agenter? Så hører det til et svar, der allerede er på listen."""
    for _ in range(12):
        if pid == os.getpid() != 1:  # nummer 1 arver også alt det, andre har startet
            return True
        try:
            pid = int(Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            return False
        if pid <= 1:
            return False
    return False


def _tail(sid: str, config: str) -> dict[str, Any]:
    """Det sidste, en Claude uden for hubben har skrevet i samtalens fil."""
    path = _paths.get(sid) or claude_live._transcript(Path(config), sid)
    if not path:
        return {}
    _paths[sid] = path
    try:
        size = path.stat().st_size
        if (hit := _tails.get(sid)) and hit[0] == size:
            return hit[1]
        with path.open("rb") as f:
            f.seek(max(0, size - TAIL))
            lines = f.read().split(b"\n")
    except OSError:
        _paths.pop(sid, None)
        return {}
    out: dict[str, Any] = {}
    done: set[str] = set()
    for raw in reversed(lines):
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(ev, dict) or ev.get("isSidechain") or ev.get("type") not in ("user", "assistant"):
            continue
        message = ev.get("message") or {}
        blocks = [b for b in message.get("content") or () if isinstance(b, dict)] if isinstance(message.get("content"), list) else []
        if ev["type"] == "user":
            done |= {str(b.get("tool_use_id")) for b in blocks if b.get("type") == "tool_result"}
            out.setdefault("say", "Tænker")
            continue
        used = next((b for b in blocks if b.get("type") == "tool_use" and str(b.get("id")) not in done), None)
        if used and "say" not in out:
            step = flow.step(str(used.get("name")), used.get("input"))
            out["step"] = {"kind": step["kind"], "label": flow.words(step)}
        out.setdefault("say", "Skriver" if any(b.get("type") == "text" for b in blocks) else "Tænker")
        if message.get("model"):
            out["model"] = message["model"]
            break
    _tails[sid] = (size, out)
    return out


def _outside(sid: str, there: dict[str, Any], provider: str) -> dict[str, Any]:
    since = there.get("statusUpdatedAt")
    return {"kind": "main", "provider": provider, "model": "", "since": since / 1000 if isinstance(since, (int, float)) else None, "say": "Arbejder", "sid": sid, "config": there.get("config", "")}


def _build() -> list[dict[str, Any]]:
    elsewhere = claude_live.working_elsewhere()
    old = handover.runs_elsewhere()
    out, known = [], set()
    for c in list_chats():
        cid = c["id"]
        row = list_row(cid)
        sids = [s for s in row.get("sids") or () if s]
        known.update(sids)
        run = _ACTIVE_RUNS.get(cid)
        there = next((s for s in sids if s in elsewhere), None)
        agents: list[dict[str, Any]] = []
        if run:
            agents = _agents(cid, run)
        elif cid in old:
            r = old[cid]
            agents = [{"kind": "main", "provider": r.get("provider", ""), "model": r.get("model", ""), "say": str(r.get("status") or "").rstrip(".… "),
                       "since": int(time.time()) - int(r.get("elapsed_s") or 0)}]
            agents += _gemini(cid, r, agents[0]["since"])
        elif there:
            agents = [_outside(there, elsewhere[there], c["provider"]), *_helpers(cid)]
        else:
            agents = _helpers(cid)
        agents += side.rows(cid)  # fra de andre udbydere
        if c["resume"] and not agents:  # det kan vare lidt, når det gamle program stadig er i gang
            agents = [{"kind": "main", "provider": c["provider"], "model": "", "say": "Fortsætter om lidt", "since": None}]
        if c.get("ask"):  # der arbejdes ikke, før brugeren har svaret
            if not agents:
                agents = [{"kind": "main", "provider": c["provider"], "model": "", "since": None}]
            first = next((a for a in agents if a["kind"] == "main"), agents[0])
            first.pop("step", None)
            first.update(say=spoerg.WAIT, ask=True)
        if agents or c["queued"]:
            out.append({"id": cid, "title": c["title"], "provider": c["provider"], "asked": row.get("asked", ""), "agents": agents, "queued": c["queued"], "next": row.get("next"),
                        # Et program, hubben ikke selv har startet, kan den heller ikke stoppe.
                        "outside": bool(c["outside"]), "stop": bool(agents) and not c["outside"] and (is_running(cid) or c["resume"] or bool(there) or bool(c.get("ask")) or any(a.get("task") for a in agents))})
    for sid, there in elsewhere.items():
        if sid in known or "sessionId" not in there:
            continue
        row = list_row(sid, True)  # arkiveret eller slettet
        if row.get("sync_hidden") or _hub_started(int(there.get("pid") or 0)):
            continue
        name = there.get("name") if there.get("nameSource") not in (None, "derived") else ""
        account = next((a for a in (x["id"] for x in accounts.everyone() if accounts.is_claude(x["id"])) if str(accounts.home(a)) == str(there.get("config"))), "claude-primary")
        out.append({"id": "" if row.get("deleted") else row.get("id", ""), "key": sid, "title": row.get("title") or str(name or Path(str(there.get("cwd") or "")).name or "Claude"), "provider": account,
                    "agents": [_outside(sid, there, account)], "queued": 0, "next": None, "outside": True, "stop": False})
    out.sort(key=lambda c: (not c["agents"], -min((a.get("since") or 0 for a in c["agents"] if not a.get("wait")), default=0), c["id"]))
    return out


def snapshot() -> list[dict[str, Any]]:
    global _made
    with _lock:
        if time.monotonic() - _made[0] >= FRESH_S:
            _made = (time.monotonic(), _build())
        return _made[1]


def _number(chats: list[dict[str, Any]]) -> int:
    return sum(1 for c in chats for a in c["agents"] if not a.get("wait") and not a.get("lead") and not a.get("done"))


def count() -> int:
    return _number(snapshot())


def by_chat() -> dict[str, int]:
    """Hvor mange der arbejder i hver samtale. Kaldes lige efter count, så der ikke bygges igen."""
    return {c["id"]: n for c in _made[1] if c["id"] and (n := _number([c]))}


def current() -> list[dict[str, Any]]:
    """snapshot med det, en Claude uden for hubben sidst har skrevet."""
    now = snapshot()
    with _reading:
        return _with_tails(now)


def _full() -> list[dict[str, Any]]:
    return watch.mark_stalled(current())


def _with_tails(now: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chats, here = [], set()
    for c in now:
        agents = []
        for a in c["agents"]:
            a = dict(a)
            if sid := a.pop("sid", ""):
                here.add(sid)
                a.update(_tail(sid, a.pop("config")))
                # Livstegnet er, hvornår der sidst blev skrevet i filen, så en agent, der bliver ved med at "Skrive", ikke ser ud til at stå stille
                try:
                    a["at"] = max(_paths[sid].stat().st_mtime, a.get("since") or 0)
                except (KeyError, OSError):
                    a["at"] = time.time()  # filen kan ikke findes, og så ved vi ikke, om den står stille
            agents.append(a)
        chats.append({**c, "agents": agents})
    for old in set(_tails) - here:
        _tails.pop(old, None)
        _paths.pop(old, None)
    return chats


@router.post("/api/udbyder")
async def api_side(request: Request, body: dict[str, Any]):
    # Kun agenternes egne processer. En side i en browser inde i hubben sender altid Origin med.
    if request.headers.get("origin") or request.headers.get("sec-fetch-site") or not await styring.from_agent(request, str(body.get("chat") or "")):
        raise HTTPException(status_code=403, detail="Kun for agenter i hubben")
    if not styring.is_from(request, str(body.get("chat") or "")):
        return {"error": styring.NOT_YOURS}
    if body.get("cmd") == "list":
        return {"rows": await asyncio.to_thread(side.ready)}
    if body.get("cmd") == "answer":
        return side.answer(str(body.get("chat") or ""), str(body.get("id") or ""))
    try:
        return {"id": side.begin(str(body.get("chat") or ""), body)}
    except side.Refused as exc:
        return {"error": str(exc)}


_RELEASE: dict[str, Any] = {"t": 0.0, "v": None}
_RELEASE_REPO = "MRDonnii/ai-cli-hub"


def release() -> dict[str, Any] | None:
    """Status for den seneste udgivelse på GitHub (kun hvis AI_HUB_SHOW_RELEASES=1). Cachet i 60 sek."""
    if os.environ.get("AI_HUB_SHOW_RELEASES") != "1":
        return None
    if time.monotonic() - _RELEASE["t"] < 60:
        return _RELEASE["v"]
    found = _RELEASE["v"]
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{_RELEASE_REPO}/actions/runs?per_page=15",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": "ai-cli-hub"})
        with urllib.request.urlopen(req, timeout=5) as res:
            runs = json.load(res).get("workflow_runs") or []
        # udgivelsen er den kørsel, hvis titel starter med versionsnummeret (fx "v4.34.0: …")
        run = next((r for r in runs if re.match(r"v\d", r.get("display_title") or "")), None)
        if run:
            found = {"titel": (run.get("display_title") or "")[:120], "status": run.get("status") or "",
                     "resultat": run.get("conclusion") or "", "url": run.get("html_url") or ""}
    except Exception:
        pass  # ingen netforbindelse: behold det sidste svar
    _RELEASE.update(t=time.monotonic(), v=found)
    return found


@router.get("/api/working")
async def api_working(have: str = "", _user: str = Depends(get_current_user)):
    chats = await asyncio.to_thread(_full)
    alerts = await asyncio.to_thread(watch.alerts, chats)
    sig = hashlib.md5(json.dumps({"c": chats, "a": alerts}).encode()).hexdigest()
    udgivelse = await asyncio.to_thread(release)
    return {
        "chats": None if have == sig else chats,
        "alerts": None if have == sig else alerts,
        "sig": sig,
        "n": _number(chats),
        "watch_n": len(alerts),
        "now": time.time(),
        "udgivelse": udgivelse,
    }


class StopBody(BaseModel):
    task: str = ""


class StopHelperBody(BaseModel):
    chat_id: str
    helper_id: str


@router.post("/api/working/stop-helper")
async def api_stop_helper(body: StopHelperBody, _user: str = Depends(get_current_user)):
    """Stopper én hjælper."""
    res = stop_helper(body.chat_id, body.helper_id)
    if not res["ok"]:
        raise HTTPException(status_code=409, detail=res["reason"])
    return res


class BudgetBody(BaseModel):
    turns: int | None = None  # 0: intet loft
    tokens: int | None = None
    go_on: bool = False  # brugeren har trykket Fortsæt


@router.get("/api/chats/{chat_id}/budget")
async def api_budget(chat_id: str, _user: str = Depends(get_current_user)):
    """Loftet for samtalen, og hvor meget der er brugt."""
    chat = await asyncio.to_thread(load_chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Samtalen findes ikke")
    return budget_status(chat)


@router.post("/api/chats/{chat_id}/budget")
async def api_set_budget(chat_id: str, body: BudgetBody, _user: str = Depends(get_current_user)):
    try:
        return await asyncio.to_thread(set_budget_limit, chat_id, body.turns, body.tokens, body.go_on)
    except ValueError:
        raise HTTPException(status_code=404, detail="Samtalen findes ikke") from None


# Ligger under samtalen, så kaldet når frem til den udgave af hubben, der har svaret i gang.
@router.post("/api/chats/{chat_id}/stop")
async def api_stop(chat_id: str, body: StopBody, _user: str = Depends(get_current_user)):
    """Stopper alt, hvad hubben har i gang i samtalen, eller kun én hjælper."""
    global _made
    if body.task.startswith(("s:", "p:")):  # en agent fra en anden udbyder
        if not side.stop(chat_id, body.task):
            raise HTTPException(status_code=409, detail="Den er allerede færdig")
        await asyncio.sleep(0.5)
        _made = (-9.0, [])
        return {"ok": True}
    if body.task.startswith("g:"):  # en af Geminis hjælpere
        res = stop_helper(chat_id, body.task)
        if not res["ok"]:
            raise HTTPException(status_code=409, detail=res["reason"])
        return {"ok": True}
    live = claude_live.live_of(chat_id)
    tasks = [h["task"] for h in (live.helpers.list() if live else ()) if h["task"] and body.task in ("", h["task"])]
    if body.task and not tasks:
        raise HTTPException(status_code=409, detail="Den er allerede færdig")
    for task in tasks:
        live.ask("hjaelper", {"subtype": "stop_task", "task_id": task})
    stopped = bool(tasks)
    if not body.task:
        stopped = side.stop(chat_id) or stopped
        if (load_chat(chat_id) or {}).get("resume"):  # det venter på at fortsætte
            resume.drop(chat_id)
            stopped = True
        if live and live.background:
            live.stop_background()  # også kommandoer, der ikke står på listen
            stopped = True
        if is_running(chat_id):
            stopped = await cancel_and_wait(chat_id) or stopped
        elif live and (not live.idle.is_set() or spoerg.waiting(chat_id)):
            await claude_live.stop_current(chat_id)
            stopped = True
    if not stopped:
        raise HTTPException(status_code=409, detail="Den er allerede færdig")
    for _ in range(20):  # Claude siger selv til, når hjælperen er stoppet
        if not live or not any(h["task"] in tasks for h in live.helpers.list()):
            break
        await asyncio.sleep(0.1)
    _made = (-9.0, [])
    return {"ok": True}
