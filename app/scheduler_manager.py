"""Planlagte opgaver: hver dag, udvalgte ugedage, hver N. time eller én gang.

Hver opgave husker, hvor langt den er nået ("slot"). Er næste tidspunkt derefter passeret, kører den én gang, og
"slot" flyttes frem til nu. Derfor bliver en opgave, der blev sprunget over, mens hubben var slukket, til én kørsel."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from app import backup, claude_live, cli_manager, filer, handover, push, ram_guard, rc_manager, reset_plan, sprog
from app.chat_manager import active_here, create_chat, is_archived, is_running, load_chat, save_changes, stream_chat_turn
from app.cli_manager import start_cli_update

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
SCHED_FILE = DATA_DIR / "schedules.json"

REPEATS = ("daily", "weekly", "hourly", "once")
EVERY = (1, 2, 3, 4, 6, 8, 12)  # går op i et døgn, så klokkeslættene er de samme hver dag
NEW_FIELDS: dict[str, Any] = {"repeat": "daily", "days": [], "every": 1, "date": "", "same_chat": False, "only_news": False, "ultracode": None}
WORKING = "Kører..."
ONLY_NEWS = "Dette er en planlagt opgave. Er der ikke noget, brugeren behøver at vide eller gøre, så svar kun med ordene: "

_LOOP_TASK: asyncio.Task[Any] | None = None
_CLI_WATCH_TASK: asyncio.Task[Any] | None = None
_running: dict[str, asyncio.Task[None]] = {}


def _default_data() -> dict[str, Any]:
    return {
        "auto_update_clis": {
            "enabled": True,
            "hour": 4,
            "minute": 0,
            "last_run_date": "",
            "last_status": "",
        },
        "auto_backup": {
            "enabled": False,
            "hour": 3,
            "minute": 30,
            "last_run_date": "",
            "last_status": "",
        },
        "tasks": [],
    }


def busy() -> bool:
    """Også mens en opgave gøres klar, og svaret endnu ikke er begyndt."""
    return bool(_running) or reset_plan.busy()


def _load() -> dict[str, Any]:
    """Rejser filer.FilFejl, hvis filen er der, men ikke kan læses. Ellers ville opgaverne blive skrevet over med ingenting."""
    return _whole(filer.read(SCHED_FILE, {}))


def _whole(data: dict[str, Any]) -> dict[str, Any]:
    for key, value in _default_data().items():
        data.setdefault(key, value)
    return data


@contextlib.contextmanager
def _edit() -> Iterator[dict[str, Any]]:
    """Læs, ret og gem under lås. Under en opdatering kører to udgaver af hubben side om side."""
    with filer.edit(SCHED_FILE, {}) as data:
        yield _whole(data)


def get_schedules() -> dict[str, Any]:
    data, now = _load(), time.time()
    for t in data["tasks"]:
        t.update({k: t.get(k, v) for k, v in NEW_FIELDS.items()}, **_rights(t))
        t["running"] = _at_work(t)
        t["next_at"] = next_after(t, _slot(t, now)) if t.get("enabled") else None
        t["due"] = bool(t["next_at"] and t["next_at"] <= now)  # tidspunktet er passeret, men den er ikke kommet i gang endnu
    return {**data, "offset": (time.localtime(now).tm_gmtoff or 0) // 60}


# --- Hvornår ---

def _clock(day: date, t: dict[str, Any]) -> float:
    """Klokkeslættet som sekunder. Findes det ikke (sommertid), bliver det en time senere, og findes det to gange, gælder det første."""
    return datetime(day.year, day.month, day.day, int(t.get("hour", 7)), int(t.get("minute", 30))).timestamp()


def next_after(t: dict[str, Any], after: float) -> float | None:
    """Det første tidspunkt efter `after`."""
    repeat, start = t.get("repeat", "daily"), datetime.fromtimestamp(after)
    if repeat == "once":
        at = _clock(date.fromisoformat(t["date"]), t)
        return at if at > after else None
    if repeat == "hourly":
        every, first = int(t.get("every", 1)), after - start.minute * 60 - start.second - start.microsecond / 1e6
        for i in range(30):
            at = round(first) + int(t.get("minute", 0)) * 60 + i * 3600
            local = datetime.fromtimestamp(at)
            if at > after and local.hour % every == int(t.get("hour", 0)) % every and (every == 1 or not local.fold):
                return at
        return None
    for i in range(9):
        day = start.date() + timedelta(days=i)
        if (repeat != "weekly" or day.weekday() in t.get("days", [])) and (at := _clock(day, t)) > after:
            return at
    return None


def _slot(t: dict[str, Any], now: float) -> float:
    if "slot" in t:
        return t["slot"]
    # Gemt, før opgaver huskede det: den fra i dag må ikke køre igen, og ældre tidspunkter tæller ikke.
    done_today = t.get("last_run_date") == datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    return int(now if done_today else now - 3600)


def set_auto_update(enabled: bool, hour: int = 4, minute: int = 0) -> dict[str, Any]:
    with _edit() as data:
        data["auto_update_clis"].update(enabled=bool(enabled), hour=max(0, min(23, int(hour))), minute=max(0, min(59, int(minute))))
    return data["auto_update_clis"]


def set_auto_backup(enabled: bool, hour: int = 3, minute: int = 30) -> dict[str, Any]:
    with _edit() as data:
        data["auto_backup"].update(enabled=bool(enabled), hour=max(0, min(23, int(hour))), minute=max(0, min(59, int(minute))))
    return data["auto_backup"]


def upsert_task(
    name: str,
    prompt: str,
    provider: str = "claude-primary",
    model: str = "",
    cwd: str = f"{Path.home()}/projects",
    hour: int = 7,
    minute: int = 30,
    enabled: bool = True,
    task_id: str | None = None,
    repeat: str = "daily",
    days: list[int] | None = None,
    every: int = 1,
    date: str = "",
    same_chat: bool = False,
    only_news: bool = False,
    chat_id: str = "",
    mode: str | None = None,
    surface: str | None = None,
    ultracode: str | None = None,
) -> dict[str, Any]:
    """mode og surface er det, agenten må. Mangler de, bliver de, som de var. Det samme gælder Ultracode, hvor "same" er som i samtalen."""
    now = int(time.time())
    when = {
        "hour": max(0, min(23, int(hour))), "minute": max(0, min(59, int(minute))), "repeat": repeat if repeat in REPEATS else "daily",
        "days": sorted({int(d) for d in days or [] if 0 <= int(d) <= 6}), "every": int(every) if int(every) in EVERY else 1, "date": date if repeat == "once" else "",
    }
    if repeat == "weekly" and not when["days"]:
        raise ValueError("Vælg mindst én ugedag.")
    if repeat == "once":
        try:
            ahead = next_after(when, now) is not None
        except ValueError:
            raise ValueError("Vælg en dato.") from None
        if enabled and not ahead:
            raise ValueError("Tidspunktet er allerede passeret. Vælg et senere.")
    what = {"prompt": prompt.strip(), "provider": provider, "model": model, "cwd": cwd, "same_chat": bool(same_chat), "only_news": bool(only_news)}
    with _edit() as data:
        t = next((t for t in data["tasks"] if t["id"] == task_id), None) if task_id else None
        if t is None:
            if task_id:
                raise ValueError("Opgaven er slettet i mellemtiden.")
            t = {
                "id": secrets.token_hex(4), "name": "Planlagt opgave", "slot": now,
                "last_run_date": "", "last_run_at": None, "last_chat_id": chat_id if same_chat and chat_id else None, "last_status": "Ikke kørt endnu",
            }
            data["tasks"].append(t)
        elif any(t.get(k, NEW_FIELDS.get(k)) != v for k, v in {**when, "enabled": bool(enabled)}.items()):
            t["slot"] = now  # et nyt tidspunkt tæller herfra, så noget, der allerede er passeret, ikke går i gang
        rights = _rights({**t, "same_chat": same_chat or t.get("same_chat")})
        many = rights["ultracode"] if ultracode is None else None if ultracode == "same" else claude_live.size_of(ultracode)
        what.update(mode=mode or rights["mode"], surface=surface or rights["surface"], ultracode=many)
        t.update(what, **when, name=name.strip() or t["name"], enabled=bool(enabled))
    return t


def set_enabled(task_id: str, enabled: bool) -> dict[str, Any]:
    """Kun til eller fra. Resten kan være rettet på en anden enhed, siden listen blev vist."""
    now = int(time.time())
    with _edit() as data:
        t = next((t for t in data["tasks"] if t["id"] == task_id), None)
        if t is None:
            raise ValueError("Opgaven er slettet i mellemtiden.")
        if enabled and t.get("repeat") == "once" and next_after(t, now) is None:
            raise ValueError("Tidspunktet er allerede passeret. Vælg et senere.")
        if bool(t.get("enabled")) != enabled:
            t.update(enabled=enabled, slot=now)  # det, der er passeret imens, går ikke i gang nu
    return t


def delete_task(task_id: str) -> bool:
    with _edit() as data:
        before = len(data["tasks"])
        data["tasks"] = [t for t in data["tasks"] if t["id"] != task_id]
    return len(data["tasks"]) < before


# --- Kørsel ---

def _change(task_id: str, **fields: Any) -> None:
    """Filen læses igen hver gang, for brugeren kan have rettet i opgaverne imens."""
    with _edit() as data:
        for t in data["tasks"]:
            if t["id"] == task_id:
                t.update(fields)


def _rights(t: dict[str, Any]) -> dict[str, Any]:
    """Hvad agenten må. Ældre opgaver har det ikke gemt: de følger den samtale, de fortsætter i."""
    chat = {} if t.get("mode") or not (t.get("same_chat") and t.get("last_chat_id")) else load_chat(t["last_chat_id"]) or {}
    return {"mode": t.get("mode") or chat.get("mode") or "auto", "surface": t.get("surface") or chat.get("surface") or "agent",
            "ultracode": t.get("ultracode")}  # None: som i samtalen


def _going(chat_id: str) -> bool:
    """Også når svaret blev afbrudt og fortsætter om lidt."""
    return is_running(chat_id) or bool((load_chat(chat_id) or {}).get("resume"))


def _taken(t: dict[str, Any]) -> bool:
    """Er samtalen, den skal fortsætte i, optaget? Også af en anden opgave, der lige er sat i gang, eller af den gamle udgaves agenter."""
    chat_id = t.get("same_chat") and t.get("last_chat_id")
    return bool(chat_id) and (_going(chat_id) or chat_id in push.planned_chats or chat_id in handover.behind())


def _at_work(t: dict[str, Any]) -> bool:
    """Også når det er den forrige udgave af hubben, der er ved at gøre opgaven færdig."""
    return t["id"] in _running or (t.get("last_status") == WORKING and bool(t.get("last_chat_id")) and _going(t["last_chat_id"]))


async def _run(t: dict[str, Any], chat_id: str, again: Any = None) -> None:
    status, planned = "", push.planned_chats[chat_id]
    try:
        async for chunk in again or stream_chat_turn(
            chat_id=chat_id, raw_prompt=t["prompt"], provider=t.get("provider"), model=t.get("model") or None, cwd=t.get("cwd"), only_cwd=True, **_rights(t),
            note=f"{ONLY_NEWS}{sprog.pick(push.NOTHING, push.NOTHING_EN)}." if t.get("only_news") else "",
        ):
            if chunk.startswith("data: ") and (event := json.loads(chunk[6:])).get("type") == "error":
                status = f"Fejl: {event.get('message') or 'den kunne ikke startes'}"
        while is_running(chat_id):
            await asyncio.sleep(0.1)
        chat = load_chat(chat_id) or {}
        if chat.get("resume") and not status:
            return  # blev afbrudt og fortsætter om lidt, så opgaven er stadig i gang
        last = chat.get("messages", [])[-1:]
        said = str(last[0].get("content", "")) if last else ""
        if not status and last:
            status = (
                "Stoppet" if last[0].get("stopped") else f"Fejl: {push.first_line(said.rpartition('⚠️')[2])}" if planned["failed"]
                else push.NOTHING if planned["only_news"] and push.is_nothing(said) else "OK"
            )
    except Exception as exc:
        status = f"Fejl: {exc}"
    finally:
        push.planned_chats.pop(chat_id, None)
        _running.pop(t["id"], None)
    with contextlib.suppress(filer.FilFejl):  # svaret er der. Kun listen kan ikke læses, og det siger siden
        _change(t["id"], last_run_at=int(time.time()), last_status=status or "OK")


def gave_up(chat_id: str, status: str = "Fejl: Svaret blev afbrudt") -> None:
    if t := waiting_for(chat_id):
        _change(t["id"], last_run_at=int(time.time()), last_status=status)


def waiting_for(chat_id: str) -> dict[str, Any] | None:
    """Opgaven, der var i gang i samtalen, da hubben stoppede."""
    try:
        tasks = _load()["tasks"]
    except filer.FilFejl:
        return None
    return next((t for t in tasks if t.get("last_chat_id") == chat_id and t.get("last_status") == WORKING and t["id"] not in _running), None)


async def carry_on(t: dict[str, Any], chat_id: str, again: Any) -> None:
    """Opgavens svar blev afbrudt og fortsætter nu."""
    push.planned_chats[chat_id] = {"only_news": bool(t.get("only_news")), "failed": False}
    task = _running[t["id"]] = asyncio.create_task(_run(t, chat_id, again))
    await task


def _start(t: dict[str, Any], **reached: Any) -> str:
    """Sætter opgaven i gang. Hvor langt den er nået, gemmes først, så en genstart midt i det hele ikke giver to kørsler."""
    if handover.resting():
        raise ValueError("Hubben er ved at genstarte. Prøv igen om lidt.")
    chat_id = t.get("last_chat_id") if t.get("same_chat") else None
    chat = load_chat(chat_id) if chat_id else None
    if not chat or chat.get("deleted") or is_archived(chat):
        chat_id = create_chat(title=t["name"], cwd=t.get("cwd"), provider=t.get("provider", "claude-primary"), model=t.get("model", ""), **_rights(t))["id"]
        if t.get("cwd"):  # en ny samtale hører til opgavens mappe, også når den mangler
            save_changes(chat_id, {"cwd": t["cwd"]})
    _change(t["id"], last_chat_id=chat_id, last_status=WORKING, **reached)
    push.planned_chats[chat_id] = {"only_news": bool(t.get("only_news")), "failed": False}  # samtalen er optaget herfra
    _running[t["id"]] = asyncio.create_task(_run(t, chat_id))
    return chat_id


async def run_task_now(task_id: str) -> dict[str, Any]:
    t = next((t for t in _load()["tasks"] if t["id"] == task_id), None)
    if not t:
        raise ValueError("Opgave ikke fundet")
    if _at_work(t) or _taken(t):
        return {"started": False, "chat_id": t["last_chat_id"]}  # den er i gang: vis den
    return {"started": True, "chat_id": _start(t)}


async def _watch_cli_updates(jobs: dict[str, dict[str, Any]], launch_errors: dict[str, str]) -> None:
    deadline = time.monotonic() + getattr(cli_manager, "UPDATE_TIMEOUT_S", 300) + 30
    while any(j.get("status") == "running" for j in jobs.values()) and time.monotonic() < deadline:
        await asyncio.sleep(1.0)
    ok_ids = [cid for cid, j in jobs.items() if j.get("status") == "success"]
    err_ids = [cid for cid, j in jobs.items() if j.get("status") != "success"] + list(launch_errors)
    # Var den allerede nyest, er der intet at genstarte for.
    if "claude" in ok_ids and "up to date" not in str(jobs["claude"].get("output") or "").lower():
        with contextlib.suppress(Exception):
            await asyncio.to_thread(rc_manager.restart_idle_services)
    parts: list[str] = []
    if ok_ids:
        parts.append(f"OK ({', '.join(ok_ids)})")
    if err_ids:
        parts.append(f"Fejl ({', '.join(err_ids)})")
    summary = " · ".join(parts) or "Ingen opdateret"
    with contextlib.suppress(filer.FilFejl):
        with _edit() as data:
            data["auto_update_clis"]["last_status"] = summary


async def _update_programs(now: datetime) -> None:
    global _CLI_WATCH_TASK
    today = now.strftime("%Y-%m-%d")
    au = _load()["auto_update_clis"]
    start_hour = int(au.get("hour", 4))
    start_min = int(au.get("minute", 0))
    end_hour = min(23, start_hour + 2)
    if not au.get("enabled") or au.get("last_run_date") == today or (now.hour, now.minute) < (start_hour, start_min) or now.hour > end_hour:
        return
    with _edit() as data:
        data["auto_update_clis"].update(last_run_date=today, last_status=f"Startet {now.strftime('%H:%M')}")
    jobs: dict[str, dict[str, Any]] = {}
    launch_errors: dict[str, str] = {}
    from app import accounts as _accounts
    for cid in ("claude", "codex", "agy", "grok"):
        if _accounts.family_paused(cid):
            continue
        try:
            jobs[cid] = await start_cli_update(cid)
        except Exception as exc:
            launch_errors[cid] = str(exc)
    if jobs:
        _CLI_WATCH_TASK = asyncio.create_task(_watch_cli_updates(jobs, launch_errors))
    elif launch_errors:
        with contextlib.suppress(filer.FilFejl):
            with _edit() as data:
                data["auto_update_clis"]["last_status"] = f"Fejl ({', '.join(launch_errors)})"


async def _run_auto_backup(now: datetime) -> None:
    today = now.strftime("%Y-%m-%d")
    ab = _load().get("auto_backup") or {}
    start_hour = int(ab.get("hour", 3))
    start_min = int(ab.get("minute", 30))
    end_hour = min(23, start_hour + 2)
    if not ab.get("enabled") or ab.get("last_run_date") == today or (now.hour, now.minute) < (start_hour, start_min) or now.hour > end_hour:
        return
    with _edit() as data:
        data["auto_backup"].update(last_run_date=today, last_status=f"Startet {now.strftime('%H:%M')}")
    try:
        res = await asyncio.to_thread(backup.scheduled_snapshot)
        status = f"OK ({res.get('file') or 'snapshot'})"
    except Exception as exc:
        status = f"Fejl: {exc}"
    with contextlib.suppress(filer.FilFejl):
        with _edit() as data:
            data["auto_backup"]["last_status"] = status


async def tick(now: float | None = None) -> None:
    now = time.time() if now is None else now
    try:
        await reset_plan.tick()
    except Exception as exc:  # de andre opgaver skal køre alligevel
        print(f"[AI-CLI-Hub] Planlagte nulstillinger: {exc!r}", flush=True)
    await _update_programs(datetime.fromtimestamp(now))
    await _run_auto_backup(datetime.fromtimestamp(now))
    for t in _load()["tasks"]:
        slot = _slot(t, now)
        if "slot" not in t:
            _change(t["id"], slot=slot)
        try:
            at = next_after(t, slot) if t.get("enabled") else None
            if at is None or at > now:
                continue
            if _at_work(t) and t.get("repeat") != "once":
                _change(t["id"], slot=int(now))  # den forrige er ikke færdig: vent til næste gang
            elif not _at_work(t) and not _taken(t) and ram_guard.may_begin(bool(_running or active_here())):  # ellers prøves den igen om lidt
                today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
                _start(t, slot=int(now), last_run_date=today, enabled=t.get("repeat") != "once")
        except Exception as exc:
            print(f"[AI-CLI-Hub] En planlagt opgave kunne ikke startes: {exc!r}", flush=True)


async def _scheduler_loop() -> None:
    said = ""
    while True:
        if not handover.is_active() or handover.resting():
            await asyncio.sleep(1)
            continue
        try:
            await tick()
            said = ""
        except Exception as exc:
            if said != repr(exc):
                print(f"[AI-CLI-Hub] Planlagte opgaver: {exc!r}", flush=True)
            said = repr(exc)
        await asyncio.sleep(20)


def start_scheduler() -> None:
    global _LOOP_TASK
    if _LOOP_TASK is None or _LOOP_TASK.done():
        _LOOP_TASK = asyncio.create_task(_scheduler_loop())
