"""Puls: løse ender og det, der skal være i orden. Kun aflæsning af det, hubben allerede ved, og ingen AI-kald.

Hver kilde hentes for sig og gemmes et stykke tid. Går en galt, mangler kun den.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from app import accounts, app_projects, backup, cli_manager, prefs, push, ram_guard, reserve, scheduler_manager, self_update, smart, spoerg, todo, watch, workspace_tools
from app.chat_manager import is_running, list_chats

RECENT_S = 14 * 86400
GIT_TTL_S = 300
GIT_BUDGET_S = 30  # længere må en gennemgang af mapperne ikke tage
MOST_FOLDERS = 80
SLOW_TTL_S, QUICK_TTL_S = 600, 60
CHECK_TIMEOUT_S = 20

ENGLISH = {"backup": "Backup", "reserve": "Standby", "disk": "Disk space", "memory": "Memory", "update": "The hub", "agents": "AI programs",
           "accounts": "Accounts", "schedules": "Scheduled tasks"}  # navnene i dagens overblik på engelsk

_git: tuple[float, list[dict[str, Any]]] | None = None
_git_lock = threading.Lock()
_made: dict[str, tuple[float, dict[str, Any] | None]] = {}


def _mark(*parts: Any) -> str:
    return hashlib.md5("|".join(str(p) for p in parts).encode()).hexdigest()[:10]


def _log(what: str, exc: BaseException) -> None:
    print(f"[AI-CLI-Hub] Puls kunne ikke se {what}: {exc!r}", flush=True)


# --- Løse ender ---

def _item(key: str, kind: str, title: str, line: str, chat_id: str = "", path: str = "", at: float = 0) -> dict[str, Any]:
    return {"key": key, "kind": kind, "title": title, "line": line, "chat_id": chat_id, "path": path, "at": int(at)}


def _questions(now: float, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Samtaler, der venter på dig: et åbent spørgsmål, eller et svar der sluttede med et. Også når det er læst."""
    out = []
    for r in rows:
        cid = r["id"]
        if ask := r.get("ask"):
            asked = next(iter(spoerg.view(cid)), {})
            at = asked.get("at") or r.get("updated_at") or now
            out.append(_item(f"question:{cid}:{_mark(ask.get('ids'))}", "question", r["title"], str(ask.get("text") or "Venter på dit svar."), cid, at=at))
            continue
        line = str(r.get("question") or "") or ("Venter på dit svar." if r.get("last_asks") else "")
        at = r.get("last_at") or r.get("updated_at") or 0
        if not line or now - at > RECENT_S or r.get("running") or r.get("resume") or r.get("queued") or r.get("last_failed") or r.get("last_interrupted"):
            continue
        out.append(_item(f"question:{cid}:{_mark(at, line)}", "question", r["title"], line, cid, at=at))
    return out


def _unread(now: float, rows: list[dict[str, Any]], asked: set[str]) -> list[dict[str, Any]]:
    by_id = {r["id"]: r for r in rows}
    out = []
    for cid, n in push.news().items():
        r = by_id.get(cid)
        at = n.get("last") or (r or {}).get("updated_at") or 0
        if not r or cid in asked or n.get("failed") or n.get("asks") or r.get("running") or is_running(cid) or now - at > RECENT_S:
            continue
        out.append(_item(f"unread:{cid}:{at}", "unread", r["title"], str(r.get("preview") or "Svaret er klar"), cid, at=at))
    return out


def _folders(now: float, rows: list[dict[str, Any]]) -> list[Path]:
    """Projektmapperne og de mapper, der er arbejdet i på det seneste."""
    found: dict[str, None] = {}
    try:
        for p in sorted(app_projects.PROJECTS_DIR.iterdir()):
            if p.is_dir() and not p.name.startswith("."):
                found[str(p)] = None
    except OSError:
        pass
    for r in rows:
        if r.get("cwd") and now - (r.get("updated_at") or 0) <= RECENT_S:
            found[str(r["cwd"])] = None
    # Uden en .git i mappen eller over den er der ingen grund til at starte git
    return [p for p in map(Path, found) if any((d / ".git").exists() for d in (p, *p.parents))][:MOST_FOLDERS]


def _repo(root: str) -> dict[str, Any] | None:
    run = workspace_tools._run_git
    rc, porcelain, _ = run(root, ["status", "--porcelain=v1"], 10)
    if rc:
        return None
    changed = porcelain.splitlines()
    unpushed: list[str] = []
    rc, remotes, _ = run(root, ["remote"], 10)
    if not rc and remotes.strip():  # uden et sted at lægge dem op er der intet, der mangler at blive lagt op
        rc, out, _ = run(root, ["log", "--no-show-signature", "--branches", "--not", "--remotes", "--format=%H"], 10)
        unpushed = [] if rc else out.split()
    if not changed and not unpushed:
        return None
    lines = []
    if changed:
        lines.append("1 ændret fil er ikke gemt i git" if len(changed) == 1 else f"{len(changed)} ændrede filer er ikke gemt i git")
    if unpushed:
        lines.append("1 gemt ændring er ikke lagt op" if len(unpushed) == 1 else f"{len(unpushed)} gemte ændringer er ikke lagt op")
    rc, last, _ = run(root, ["log", "--no-show-signature", "-1", "--format=%ct"], 10)
    at = int(last.strip() or 0) if not rc and last.strip().isdigit() else 0
    for line in changed[:50]:
        try:
            at = max(at, int(os.lstat(os.path.join(root, line[3:].split(" -> ")[-1].strip('"'))).st_mtime))
        except OSError:
            pass
    return _item(f"git:{_mark(root)}:{_mark(porcelain, unpushed)}", "git", Path(root).name, " · ".join(lines), path=root, at=at)


def _scan(now: float, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out, seen = [], set()
    end = time.monotonic() + GIT_BUDGET_S
    home = str(workspace_tools.HOME.resolve())
    for folder in _folders(now, rows):
        if time.monotonic() > end:
            break
        try:
            rc, top, _ = workspace_tools._run_git(str(folder), ["rev-parse", "--show-toplevel"], 10)
            root = top.strip()
            if rc or not root or root in seen or root == home:  # hele hjemmemappen som git er opsætning og ikke et projekt
                continue
            seen.add(root)
            if item := _repo(root):
                out.append(item)
        except Exception as exc:
            _log(f"mappen {folder.name}", exc)
    return out


def _git_ends(now: float, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gemmes i nogle minutter. Spørger to på én gang, mens der ses efter, får den ene det gamle."""
    global _git
    if _git and time.monotonic() - _git[0] < GIT_TTL_S:
        return _git[1]
    if not _git_lock.acquire(blocking=_git is None):
        return _git[1] if _git else []
    try:
        if not _git or time.monotonic() - _git[0] >= GIT_TTL_S:
            _git = (time.monotonic(), _scan(now, rows))
        return _git[1]
    finally:
        _git_lock.release()


def _loose(now: float) -> list[dict[str, Any]]:
    try:
        rows = [r for r in list_chats() if not r.get("part_of")]
    except Exception as exc:
        _log("samtalerne", exc)
        rows = []
    out: list[dict[str, Any]] = []
    for what, make in (("spørgsmålene", lambda: _questions(now, rows)),
                       ("de ulæste svar", lambda: _unread(now, rows, {x["chat_id"] for x in out})),
                       ("mapperne", lambda: _git_ends(now, rows))):
        try:
            out += sorted(make(), key=lambda x: -x["at"])
        except Exception as exc:
            _log(what, exc)
    gone = todo.hidden()
    return [x for x in out if x["key"] not in gone]


async def loose(now: float | None = None) -> list[dict[str, Any]]:
    return await asyncio.to_thread(_loose, time.time() if now is None else now)


# --- Det, der skal være i orden ---
# Hver giver (niveau, linje, side der kan åbnes), eller None når den ikke er aktuel her.

Result = tuple[str, str, str] | None


def _days(age_s: float) -> str:
    days = int(age_s // 86400)
    return "fra i dag" if days < 1 else "fra i går" if days == 1 else f"{days} dage gammel"


def _backup() -> Result:
    s = backup.status()
    if not s["last_backup_at"]:
        return "warn", "Der er ikke taget en sikkerhedskopi endnu", "backup"
    return "warn" if s["stale"] else "ok", f"Den seneste sikkerhedskopi er {_days(s['age_s'])}", "backup"


def _reserve() -> Result:
    s = reserve.telemetry()
    if not s.get("configured"):
        return None
    if not s.get("reachable"):
        return "bad", "Reserven svarer ikke", "health"
    if s.get("active") and not s.get("here"):
        return "warn", "Reserven har taget over", "health"
    if s.get("ready"):
        return "warn", "Reserven er ikke klar til at tage over", "health"
    if s.get("sync_age_s") is not None and s["sync_age_s"] > 3600:
        return "warn", "Reserven har ikke fået en ny kopi i over en time", "health"
    return "ok", "Reserven er klar", "health"


def _disk() -> Result:
    free = shutil.disk_usage(todo.DATA_DIR if todo.DATA_DIR.exists() else "/").free / 1024**3
    level = "bad" if free < 2 else "warn" if free < 5 else "ok"
    return level, f"{free:.0f} GB ledig plads" if level == "ok" else f"Kun {free:.1f} GB ledig plads".replace(".", ","), "health"


def _memory() -> Result:
    step = max(int(ram_guard.status().get("level") or 0), int(ram_guard.level() or 0))
    if step >= 3:
        return "bad", "Hukommelsen er næsten fuld", "health"
    return ("warn", "Der er trængsel i hukommelsen", "health") if step == 2 else ("ok", "Der er hukommelse nok", "health")


def _update() -> Result:
    s = self_update.check_hub_update(False, prefs.update_channel())
    if s.get("update_available"):
        return "ok", "Der er en ny udgave af hubben", "updates"
    return None if s.get("fetch_error") else ("ok", "Hubben er opdateret", "updates")


async def _agents() -> Result:
    found = [c for c in await cli_manager.get_cli_status() if c.get("installed")]
    if not found:
        return None
    old = ", ".join(c["name"] for c in found if c.get("update_available"))
    return ("ok", f"Der er en ny udgave af {old}", "updates") if old else ("ok", "AI-programmerne er opdaterede", "updates")


def _accounts() -> Result:
    shown = {a["id"] for a in accounts.everyone() if accounts.active(a)}
    expired, full, seen = [], [], False
    for sub in watch._usage_snapshot().get("subscriptions") or ():
        pid = str(sub.get("chat_provider") or sub.get("id") or "")
        if not pid or (shown and pid not in shown):
            continue
        seen = True
        name = str(sub.get("name") or watch._agent_label(pid))
        if sub.get("status") == "expired":
            expired.append(name)
        elif sub.get("status") == "ok":
            every = list(sub.get("windows") or ())
            windows = [w for w in every if not w.get("model")] or every
            if windows and all(float(w.get("used_percent") or 0) >= smart.FULL for w in windows):
                full.append(name)
    if expired:
        return "bad", f"Login er udløbet: {', '.join(expired)}", "accounts"
    if full:
        return "warn", f"Kvoten er opbrugt: {', '.join(full)}", "usage"
    return ("ok", "Der er plads på dine konti", "usage") if seen else None


def _schedules() -> Result:
    on = [t for t in scheduler_manager.get_schedules().get("tasks") or () if t.get("enabled")]
    if not on:
        return None
    failed = sum(1 for t in on if watch._schedule_failed(str(t.get("last_status") or "")))
    if not failed:
        return "ok", "De planlagte opgaver kører, som de skal", "schedules"
    return "warn", "1 planlagt opgave fejlede sidst" if failed == 1 else f"{failed} planlagte opgaver fejlede sidst", "schedules"


CHECKS = (
    ("backup", "Sikkerhedskopi", QUICK_TTL_S, _backup),
    ("reserve", "Reserve", SLOW_TTL_S, _reserve),
    ("disk", "Diskplads", QUICK_TTL_S, _disk),
    ("memory", "Hukommelse", QUICK_TTL_S, _memory),
    ("update", "Hubben", SLOW_TTL_S, _update),
    ("agents", "AI-programmer", SLOW_TTL_S, _agents),
    ("accounts", "Konti", QUICK_TTL_S, _accounts),
    ("schedules", "Planlagte opgaver", QUICK_TTL_S, _schedules),
)


async def _check(key: str, label: str, ttl: int, make: Any) -> dict[str, Any] | None:
    if (hit := _made.get(key)) and time.monotonic() - hit[0] < ttl:
        return hit[1]
    try:
        got = await asyncio.wait_for(make() if inspect.iscoroutinefunction(make) else asyncio.to_thread(make), CHECK_TIMEOUT_S)
    except Exception as exc:
        _log(label.lower(), exc)
        return None
    row = None if got is None else {"key": key, "label": label, "level": got[0], "line": got[1], "open": got[2]}
    _made[key] = (time.monotonic(), row)
    return row


_waiting = 0  # spørgsmål og tjek, der venter. Vagten regner det ud, så /api/watch kun skal læse tallet


def note(ends: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    global _waiting
    _waiting = sum(1 for e in ends if e["kind"] == "question") + sum(1 for c in rows if c["level"] != "ok" and not c.get("hidden"))


def waiting_count() -> int:
    return _waiting


async def refresh_waiting() -> None:
    ends, rows = await asyncio.gather(loose(), checks())
    note(ends, rows)


async def checks() -> list[dict[str, Any]]:
    rows = await asyncio.gather(*(_check(*c) for c in CHECKS))
    return await asyncio.to_thread(_marked, [r for r in rows if r])


def _marked(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Det, man har sagt "Skjul" til, står stille, til det bliver grønt eller skifter niveau."""
    gone = todo.hidden()
    out = []
    for row in rows:
        prefix = f"check:{row['key']}:"
        if row["level"] == "ok":
            todo.unhide(prefix)
        out.append({**row, "hidden": row["level"] != "ok" and prefix + row["level"] in gone})
    return out
