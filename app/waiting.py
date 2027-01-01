"""Beskeder i kø. De ligger i hubben, så de bliver sendt, selv om telefonen er slukket."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from typing import Any

from app import accounts, afvist, claude_live, handover, raad, ram_guard, resume
from app.chat_manager import CHAT_LOCK, active_here, budget_hold, budget_status, cancel_and_wait, is_running, list_chats, load_chat, save_changes, slip_in

FIELDS = ("prompt", "provider", "model", "effort", "mode", "surface", "cwd", "skill_ids", "attachments", "spoken", "pick", "panel", "variant", "guest")
MAX = 50
_sending: dict[str, asyncio.Task[None]] = {}  # på vej til agenten. Når svaret er i gang, er samtalen her ikke mere
_tasks: set[asyncio.Task[None]] = set()
_wake = asyncio.Event()
_event_loop: asyncio.AbstractEventLoop | None = None
_loop_task: asyncio.Task[None] | None = None


def add(chat_id: str, body: dict[str, Any], first: bool = False) -> list[dict[str, Any]] | None:
    with CHAT_LOCK:
        chat = load_chat(chat_id)
        if chat is None:
            return None
        line = list(chat.get("queue") or [])
        mid = body.get("message_id") or secrets.token_hex(8)
        # Sendt igen, efter at forbindelsen var væk: den ligger her allerede eller er sendt.
        if mid not in (chat.get("received_ids") or []) and all(q["id"] != mid for q in line):
            if len(line) >= MAX:
                raise ValueError("Der er for mange beskeder i kø")
            item = {"id": mid, "created_at": int(time.time()), **{k: body.get(k) for k in FIELDS}}
            if body.get("advice"):  # rådgiveren ser på den først (advisor.py)
                item["advice"] = body["advice"]
            elif chat.get("budget_paused") and (used := budget_status(chat))["hard_reached"]:
                item["hold"] = budget_hold(used["message"])
            elif hold := next((q["hold"] for q in line if q.get("hold") and (q.get("provider") or "") == (item["provider"] or "")), None):
                item["hold"] = hold  # den må ikke komme foran dem, der venter på den samme konto
            line = [item, *line] if first else [*line, item]
            changes: dict[str, Any] = {"queue": line}
            if body.get("ultracode") is not None:  # hører til samtalen. Fulgte det med beskeden, kunne det skrive over et nyere valg
                changes.update(ultracode=claude_live.size_of(body["ultracode"]) or False, ultracode_at=int(time.time()))
            save_changes(chat_id, changes)
    wake()
    return line


def wake() -> None:
    loop = _event_loop
    if loop is not None and loop.is_running():
        try:
            if asyncio.get_running_loop() is loop:
                _wake.set()
                return
        except RuntimeError:
            pass
        try:
            loop.call_soon_threadsafe(_wake.set)
            return
        except RuntimeError:
            pass
    _wake.set()


def take(chat_id: str, message_id: str) -> dict[str, Any] | None:
    """Tager en besked ud af køen igen."""
    with CHAT_LOCK:
        chat = load_chat(chat_id) or {}
        line = list(chat.get("queue") or [])
        item = next((q for q in line if q["id"] == message_id), None)
        if item:
            save_changes(chat_id, {"queue": [q for q in line if q is not item]})
        return item


async def remove(chat_id: str, message_id: str) -> dict[str, Any] | None:
    """Brugeren tager beskeden ud igen. Har Claude fået den, tages den også tilbage dér."""
    item = await asyncio.to_thread(take, chat_id, message_id)
    if item:
        claude_live.recall(chat_id, message_id)
    return item


async def _slip(chat_id: str) -> None:
    """Er Claude i gang med et svar, får den beskederne med det samme. De bliver i køen, til den har læst dem."""
    chat = await asyncio.to_thread(load_chat, chat_id) or {}
    if chat.get("deleted"):
        return
    for item in chat.get("queue") or []:
        if claude_live.has(chat_id, item["id"]) or item["id"] in (chat.get("received_ids") or []):  # det sidste er selve spørgsmålet
            continue
        with CHAT_LOCK:  # læses igen: den kan være taget ud, rettet eller læst imens. Herfra til den er givet videre, sker der ikke andet
            chat = load_chat(chat_id) or {}
            line = chat.get("queue") or []
            now = next((q for q in line if q["id"] == item["id"]), None)
            if chat.get("deleted"):
                return
            if not now or item["id"] in (chat.get("received_ids") or []):
                continue
            if not slip_in(chat, now):
                return  # rækkefølgen må ikke ændres
            if not now.get("given"):
                save_changes(chat_id, {"queue": [{**q, "given": True} if q is now else q for q in line]})


async def send_now(chat_id: str, message_id: str) -> bool:
    """Stopper det igangværende svar og sender beskeden med det samme."""
    with CHAT_LOCK:
        line = list((load_chat(chat_id) or {}).get("queue") or [])
        item = next((q for q in line if q["id"] == message_id), None)
        if not item:
            return False
        waited = bool(item.get("hold"))
        item = {k: v for k, v in item.items() if k not in ("error", "hold")}
        ours = is_running(chat_id)
        if waited and ours:  # "Prøv igen" skal ikke stoppe en anden agents svar
            save_changes(chat_id, {"queue": [item if q["id"] == message_id else q for q in line]})
            return True
        save_changes(chat_id, {"queue": [{**item, "now": True}, *(q for q in line if q["id"] != message_id)]})
    await (cancel_and_wait(chat_id) if ours else claude_live.stop_current(chat_id))
    if not handover.is_active() and chat_id in claude_live.at_work():
        # Den nye udgave venter på agenterne i baggrunden. Det er denne, der har dem, så den sender selv beskeden.
        _begin(chat_id, item)
        return True
    if not ours:
        chat = load_chat(chat_id) or {}
        if busy_in_app(chat, await asyncio.to_thread(claude_live.working_elsewhere)):
            # En Claude, hubben ikke selv har startet, kan den ikke stoppe. Beskeden bliver stående og sendes bagefter.
            with CHAT_LOCK:  # læses igen: der kan være kommet en besked til, mens der blev ventet
                save_changes(chat_id, {"queue": [{**q, "now": False} for q in (load_chat(chat_id) or {}).get("queue") or []]})
            raise RuntimeError("Svaret kører i Claude-appen eller en terminal og kan kun stoppes dér. Beskeden sendes, når det er færdigt.")
    wake()
    return True


def move(chat_id: str, message_id: str, provider: str, model: str, effort: str) -> list[dict[str, Any]] | None:
    """Beskeden venter på en konto, der ikke svarer, og sendes til en anden. De andre, der venter på den samme, følger med."""
    with CHAT_LOCK:
        line = list((load_chat(chat_id) or {}).get("queue") or [])
        held = next((q["hold"] for q in line if q["id"] == message_id and q.get("hold")), None)
        if not held:
            return None
        held_for = held.get("for")
        line = [
            {**afvist.without(q), "provider": provider, "model": model, "effort": effort}
            if q["id"] == message_id or (held_for and (q.get("hold") or {}).get("for") == held_for)
            else q
            for q in line
        ]
        save_changes(chat_id, {"queue": line})
    wake()
    return line


def _begin(chat_id: str, item: dict[str, Any]) -> None:
    task = _sending[chat_id] = asyncio.create_task(_send(chat_id, item))
    _tasks.add(task)
    task.add_done_callback(lambda t: _done(chat_id, item["id"], t))


async def _send(chat_id: str, item: dict[str, Any]) -> None:
    if item.get("resume"):
        return await resume.run(chat_id, item["resume"])
    started = False
    refused = ""
    if there := chat_id in handover.behind():  # agenterne er hos den gamle udgave, så det er den, der skal svare
        chunks = handover.send(chat_id, {"prompt": item["prompt"], "message_id": item["id"], **{k: item[k] for k in FIELDS if item.get(k) is not None}}, item.get("guest") or "")
    else:
        chunks = raad.turn(chat_id, item["prompt"], message_id=item["id"], from_queue=True, **{k: item.get(k) for k in FIELDS if k != "prompt"})
    async for chunk in chunks:
        if started:
            continue  # svaret laves færdigt af sig selv, og siden følger det direkte
        if not chunk.startswith("data:"):  # kun et livstegn
            continue
        event = json.loads(chunk.strip()[5:])
        if event.get("type") == "error" and event.get("code") in ("busy", "gone"):
            break  # den bliver i køen. Er samtalen slettet, sendes den først, hvis den hentes frem
        if event.get("type") == "error":  # alle andre fejl: beskeden bliver i køen med fejlen, den slettes ikke
            refused = str(event.get("message") or "Den blev ikke sendt")
            break
        started = True
        if there:  # kun én udgave må skrive i samtalen, mens der svares
            await handover.taken(chat_id, item["id"])
        else:
            take(chat_id, item["id"])
        # Svaret er i gang. Det, der skrives nu, skal kunne gives videre undervejs.
        if _sending.get(chat_id) is asyncio.current_task():
            del _sending[chat_id]
        wake()
    if refused:
        take_error(chat_id, item["id"], refused)
    elif there and not started:
        await asyncio.sleep(1.5)  # så den gamle ikke spørges hele tiden


def _over(chat: dict[str, Any], item: dict[str, Any], now: float) -> bool:
    """Er det, beskeden ventede på, overstået? Forbruget er kommet igen, eller der er plads under samtalens loft."""
    if not (hold := item.get("hold")):
        return False
    if hold.get("kind") == "budget":
        return not budget_status(chat)["hard_reached"]
    return 0 < int(hold.get("until") or 0) <= now


def _ready(chat_id: str, busy: dict[str, Any]) -> dict[str, Any] | None:
    if is_running(chat_id) or not (chat := load_chat(chat_id)) or not (chat.get("resume") or chat.get("queue")):
        return None
    if chat.get("resume"):  # arbejdet, der blev afbrudt, gøres færdigt først
        r_prov = accounts.usable(str(chat["resume"].get("provider") or chat.get("provider") or ""))
        if r_prov != "auto" and accounts.is_paused(r_prov):
            what = "wait"
        else:
            what = resume.state(chat, bool(busy_in_app(chat, busy)) or chat_id in handover.behind())
        if what == "go":
            return {"id": "", "resume": chat["resume"]}
        if what == "no":
            resume.drop(chat_id, failed=not chat.get("deleted"))
        elif not (chat.get("queue") or [{}])[0].get("now"):
            return None
    if chat.get("deleted") or not (line := chat.get("queue")):
        return None
    now = time.time()
    if any(_over(chat, q, now) for q in line):
        with CHAT_LOCK:  # læses igen: brugeren kan have rettet i køen imens
            chat = load_chat(chat_id) or {}
            line = [afvist.without(q) if _over(chat, q, now) else q for q in chat.get("queue") or []]
            if line != (chat.get("queue") or []):
                save_changes(chat_id, {"queue": line})

    def _paused_item(q: dict[str, Any]) -> bool:
        target = accounts.usable(str(q.get("provider") or chat.get("provider") or ""))
        return target != "auto" and accounts.is_paused(target)

    item = next((q for q in line if not q.get("hold") and not _paused_item(q)), None)  # dem til andre konti skal ikke vente med; pausede konti sendes ikke
    if not item or item.get("error"):
        return None
    if (advice := item.get("advice")) and not item.get("now") and now < advice["until"]:
        return None
    if chat_id not in handover.behind() and not item.get("now") and busy_in_app(chat, busy):
        return None
    return item


def busy_in_app(chat: dict[str, Any], busy: dict[str, Any]) -> dict[str, Any] | None:
    sids = list((chat.get("provider_sessions") or {}).values())
    uid = str(chat.get("imported_uid") or "")
    return next((busy[s] for s in [*sids, uid.rsplit(":", 1)[-1]] if s in busy), None)


async def _loop() -> None:
    while True:
        try:
            await asyncio.wait_for(_wake.wait(), 1.5)
        except asyncio.TimeoutError:
            pass
        _wake.clear()
        try:
            resume.beat()
        except OSError:
            pass
        if handover.resting():
            continue
        try:
            if not handover.is_active():  # den nye udgave sender køen, men det er her, svaret er i gang
                for chat_id in active_here():
                    await _slip(chat_id)
                continue
            waiting = [c["id"] for c in await asyncio.to_thread(list_chats, archived=True) if (c.get("queued") or c.get("resume")) and c["id"] not in _sending]
            busy = await asyncio.to_thread(claude_live.working_elsewhere) if waiting else {}
            for chat_id in waiting:
                if is_running(chat_id):
                    await _slip(chat_id)
                    continue
                item = await asyncio.to_thread(_ready, chat_id, busy)
                if item and (item.get("now") or ram_guard.may_send(chat_id, bool(active_here() or _sending))):
                    _begin(chat_id, item)
        except Exception as exc:
            print(f"[AI-CLI-Hub] Køen kunne ikke sendes: {exc}", flush=True)
            await asyncio.sleep(3)


def _done(chat_id: str, item_id: str, task: asyncio.Task[None]) -> None:
    _tasks.discard(task)
    if _sending.get(chat_id) is task:
        del _sending[chat_id]
    if not task.cancelled() and task.exception():
        print(f"[AI-CLI-Hub] En besked i kø kunne ikke sendes: {task.exception()}", flush=True)
        take_error(chat_id, item_id, str(task.exception()))
    wake()


def take_error(chat_id: str, item_id: str, text: str) -> None:
    with CHAT_LOCK:
        line = (load_chat(chat_id) or {}).get("queue") or []
        if any(q["id"] == item_id for q in line):
            save_changes(chat_id, {"queue": [{**q, "error": text, "now": False} if q["id"] == item_id else q for q in line]})


def start() -> None:
    global _loop_task, _event_loop
    _event_loop = asyncio.get_running_loop()
    if _loop_task is None or _loop_task.done():
        _loop_task = asyncio.create_task(_loop())
