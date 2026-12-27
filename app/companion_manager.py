"""Pc-programmet: de computere, der er forbundet, og den samtale, der styrer dem.

Et ja gives altid på computeren selv og gælder én samtale. Det håndhæves begge steder: her og i programmet (desktop-tauri/src-tauri/src/control).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
from typing import Any, Callable

from fastapi import WebSocket

from app.auth import validate_token
from app.chat_manager import UPLOADS_DIR, save_upload

PROTO = 2  # ældre programmer kan ikke spørge brugeren, så dem sendes der intet til
IDLE_S = 30 * 60
ASK_S = 90
AFTER_NO_S = 60  # så længe kan den samme samtale ikke spørge igen efter et nej eller et stop
QUIET_S = 60  # klienten siger noget løbende; høres intet så længe, er den væk
MAX_SHOTS = 40
SHOT_NAME = "styring-pc.jpg"


class Refused(Exception):
    """Noget, agenten ikke må eller ikke kan. Teksten er til agenten."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code


class CompanionClient:
    def __init__(self, cid: str, ws: WebSocket, info: dict[str, Any], session: str | None = None):
        self.id = cid
        self.session = session  # login-cookien, hvis pc'en er logget ind med en
        self.session_hash = hashlib.sha256(session.encode()).hexdigest()[:24] if session else ""
        self.ws = ws
        self.name = str(info.get("hostname") or "Computer")[:60]
        self.platform = str(info.get("platform") or "")[:20]
        self.version = str(info.get("version") or "")[:20]
        self.usable = info.get("proto") == PROTO
        self.pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.chat = ""  # den samtale, der styrer eller spørger
        self.grant = ""  # hemmelig for alle andre end hubben og programmet, og kun sat efter et ja
        self.asking = ""  # det samme, mens der ventes på svaret
        self.state = "idle"
        self.since = 0
        self.last = 0.0
        self.guard: asyncio.Task[None] | None = None

    def release(self) -> None:
        self.chat = self.grant = self.asking = ""
        self.state, self.since = "idle", 0
        if self.guard and self.guard is not asyncio.current_task():
            self.guard.cancel()
        self.guard = None


_CLIENTS: dict[str, CompanionClient] = {}
_refused: dict[str, float] = {}  # samtaler, der har fået et nej eller er blevet stoppet, og hvornår


def _close_later(ws: WebSocket, code: int = 4409) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    _later(asyncio.wait_for(ws.close(code=code), 2))


def register_companion(ws: WebSocket, info: dict[str, Any], session: str | None = None) -> CompanionClient:
    client = CompanionClient(secrets.token_hex(4), ws, info, session)
    key = (client.name, client.platform, client.session_hash)
    # Uden login kan to computere med samme navn ikke skelnes, så dér smides ingen ud.
    for old in [c for c in _CLIENTS.values() if client.session_hash and (c.name, c.platform, c.session_hash) == key]:
        unregister_companion(old.id)
        _close_later(old.ws, 4409)
    _CLIENTS[client.id] = client
    return client


def unregister_companion(cid: str) -> None:
    c = _CLIENTS.pop(cid, None)
    if c:
        c.release()
        for fut in c.pending.values():
            if not fut.done():
                fut.set_exception(Refused("gone", "Forbindelsen til computeren blev afbrudt, så styringen er stoppet"))


async def close_logged_out() -> None:
    """Lukker forbindelsen til de pc'er, hvis login er trukket tilbage."""
    gone = [c for c in _CLIENTS.values() if c.session and not validate_token(c.session)]
    for client in gone:
        unregister_companion(client.id)

    async def _bye(c: CompanionClient) -> None:
        try:
            await asyncio.wait_for(c.ws.send_text(json.dumps({"type": "stop"})), 2)
        except Exception:
            pass
        await asyncio.wait_for(c.ws.close(code=4401), 2)

    # En pc, der ikke svarer, må ikke holde "Log ud" tilbage.
    await asyncio.gather(*(_bye(c) for c in gone), return_exceptions=True)


def list_companions() -> list[dict[str, Any]]:
    return [{"id": c.id, "kind": "pc", "name": c.name, "platform": c.platform, "version": c.version, "usable": c.usable, "state": c.state} for c in _CLIENTS.values()]


def connected() -> bool:
    return any(c.usable for c in _CLIENTS.values())


def control_state() -> list[dict[str, Any]]:
    return [{"id": c.id, "kind": "pc", "name": c.name, "chat": c.chat, "since": c.since, "state": c.state} for c in _CLIENTS.values() if c.chat]


async def receive_companion_message(ws: WebSocket, timeout: float | None = None) -> dict[str, Any] | None:
    """Henter næste besked fra pc-programmet og svarer på ping.

    Ingen frist som standard: det nuværende program sender kun ping på selve forbindelsen, ikke som besked, så en frist
    ville smide en computer af, der bare er i ro. Sæt først QUIET_S, når programmet sender {"type": "ping"}."""
    raw = await asyncio.wait_for(ws.receive_text(), timeout=timeout)
    msg = json.loads(raw)
    if not isinstance(msg, dict):
        return None
    if msg.get("type") == "ping":
        await asyncio.wait_for(ws.send_text(json.dumps({"type": "pong"})), timeout=5)
        return None
    return msg


def handle_companion_message(cid: str, msg: dict[str, Any]) -> None:
    client = _CLIENTS.get(cid)
    if not client:
        return
    if msg.get("type") == "ping":
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        _later(asyncio.wait_for(client.ws.send_text(json.dumps({"type": "pong"})), 5))
    elif msg.get("type") == "response":
        fut = client.pending.pop(str(msg.get("req_id")), None)
        if fut and not fut.done():
            fut.set_result(msg)
    elif msg.get("type") == "status" and client.grant:
        # Programmet bestemmer. Siger det, at der ikke styres mere, er det slut her også.
        if msg.get("chat") != client.chat or msg.get("state") not in ("active", "paused"):
            _refused[client.chat] = time.time()
            client.release()
        else:
            client.state = msg["state"]


async def _send(client: CompanionClient, action: str, payload: dict[str, Any], timeout: float, chat: str, grant: str) -> dict[str, Any]:
    req_id = secrets.token_hex(6)
    fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    client.pending[req_id] = fut
    try:
        await client.ws.send_text(json.dumps({"type": "command", "req_id": req_id, "action": action, "chat": chat, "grant": grant, "payload": payload}))
        reply = await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError:
        raise Refused("no_answer", f"{client.name} svarede ikke")
    except Refused:
        raise
    except Exception:
        raise Refused("gone", f"Forbindelsen til {client.name} er væk")
    finally:
        client.pending.pop(req_id, None)
    if not reply.get("ok"):
        raise Refused(str(reply.get("code") or "failed"), str(reply.get("error") or "Det lykkedes ikke")[:500])
    return reply


def _pick(name: str) -> CompanionClient:
    ready = [c for c in _CLIENTS.values() if c.usable]
    if not ready:
        old = "Pc-programmet på computeren er for gammelt og skal opdateres" if _CLIENTS else "Der er ingen computer forbundet"
        raise Refused("none", f"{old}. Brugeren slår det til i pc-programmet: menuen Server, »Lad agenter styre denne computer«")
    if name:
        ready = [c for c in ready if name.lower() in (c.name.lower(), c.id)]
        if not ready:
            raise Refused("none", f"Der er ingen forbundet computer, der hedder {name}. Se dem med: pc list")
    if len(ready) > 1:
        raise Refused("which", f"Skriv hvilken computer: {', '.join(c.name for c in ready)}")
    return ready[0]


def _mine(chat: str) -> CompanionClient | None:
    return next((c for c in _CLIENTS.values() if c.chat == chat and c.grant), None)


async def ask(chat: str, title: str, name: str, still: Callable[[], Any]) -> dict[str, Any]:
    """Beder om lov på computeren. `still`: rejser Refused, når samtalen ikke længere må styre noget."""
    if mine := _mine(chat):
        if name and name.lower() not in (mine.name.lower(), mine.id):
            raise Refused("busy", f"Samtalen styrer allerede {mine.name}. Stop den først med: pc stop")
        return {"name": mine.name, "already": True}
    if any(c.chat == chat for c in _CLIENTS.values()):
        raise Refused("asking", "Der er allerede spurgt. Vent på svaret")
    wait = _refused.get(chat, 0) + AFTER_NO_S - time.time()
    if wait > 0:
        raise Refused("denied", "Brugeren har lige sagt nej eller stoppet styringen. Skriv til brugeren i samtalen i stedet for at spørge på computeren igen")
    client = _pick(name)
    if client.chat:
        raise Refused("busy", f"{client.name} bruges af en anden samtale lige nu")
    grant = secrets.token_hex(24)
    client.chat, client.asking, client.state, client.since = chat, grant, "asking", int(time.time())
    try:
        info = await _send(client, "ask", {"title": title[:120], "wait_s": ASK_S}, ASK_S + 8, chat, grant)
        if client.id not in _CLIENTS:
            raise Refused("gone", f"Forbindelsen til {client.name} er væk")
        if client.asking != grant:  # brugeren trykkede stop i hubben, mens der blev spurgt. Et ja bagefter gælder ikke
            _later(_send(client, "stop", {}, 5, chat, grant))
            raise Refused("ended", "Styringen er stoppet")
    except BaseException as exc:
        if client.asking == grant:  # ellers er pladsen måske allerede en andens
            client.release()
        if isinstance(exc, Refused):
            if exc.code == "denied":
                _refused[chat] = time.time()
        else:  # agenten blev afbrudt, mens den ventede, så spørgsmålet skal væk igen
            _later(_send(client, "stop", {}, 5, chat, grant))
        raise
    client.asking = ""
    client.grant, client.state, client.since, client.last = grant, "active", int(time.time()), time.time()
    client.guard = asyncio.create_task(_guard(client, grant, still))
    return {"name": client.name, "platform": client.platform, "screens": info.get("screens") or 1}


_tasks: set[asyncio.Task[Any]] = set()


def _later(work: Any) -> None:
    async def quiet() -> None:
        try:
            await work
        except Refused:
            pass

    task = asyncio.create_task(quiet())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _guard(client: CompanionClient, grant: str, still: Callable[[], Any]) -> None:
    """Slutter, når der ikke sker noget, eller når samtalen er slettet eller åbnet for en gæst."""
    while client.grant == grant:
        await asyncio.sleep(10)
        try:
            await asyncio.to_thread(still)
            over = time.time() - client.last > IDLE_S
        except Refused:
            over = True
        if over and client.grant == grant:
            await stop_control(client.id)


async def command(chat: str, action: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    client = _mine(chat)
    if not client:
        why = "Styringen er stoppet på computeren" if time.time() - _refused.get(chat, 0) < 600 else "Denne samtale styrer ikke en computer"
        raise Refused("ended", f"{why}. Bed om lov med: pc ask")
    if time.time() - client.last > IDLE_S:
        await stop_control(client.id)
        raise Refused("ended", "Der er gået for lang tid uden noget, så styringen er slut. Bed om lov igen med: pc ask")
    client.last = time.time()
    grant = client.grant
    try:
        reply = await _send(client, action, payload, timeout, chat, grant)
    except Refused as exc:
        if exc.code in ("ended", "locked") and client.grant == grant:
            client.release()
        raise
    client.last = time.time()
    if client.grant != grant:  # stoppet imens. Svaret hører til noget, brugeren har sagt nej til
        raise Refused("ended", "Styringen er stoppet")
    return reply


def paused(chat: str) -> bool | None:
    client = _mine(chat)
    return client.state == "paused" if client else None


def _save_shot(chat: str, raw: bytes) -> str:
    path = save_upload(chat, SHOT_NAME, raw)["path"]
    for old in sorted((UPLOADS_DIR / chat).glob(f"*_{SHOT_NAME}"))[:-MAX_SHOTS]:
        old.unlink(missing_ok=True)
    return path


async def screenshot(chat: str, own_chat: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Billedet lægges i samtalens egen mappe og nævnes aldrig i en log."""
    reply = await command(chat, "screenshot", payload, 40)
    raw = base64.b64decode(reply.pop("jpeg", "") or "")
    if raw[:3] != b"\xff\xd8\xff":
        raise Refused("failed", "Der kom ikke et billede fra computeren")
    return {**reply, "path": await asyncio.to_thread(_save_shot, own_chat, raw)}


async def stop_control(cid: str) -> bool:
    client = _CLIENTS.get(cid)
    if not client or not client.chat:
        return False
    chat, grant = client.chat, client.grant
    _refused[chat] = time.time()
    client.release()  # først her, så intet kan nå igennem, mens programmet får besked
    try:
        await _send(client, "stop", {}, 5, chat, grant)
    except Refused:
        pass
    return True


async def let_go(chat: str) -> None:
    """Agenten er selv færdig. Så må den gerne spørge igen."""
    if client := _mine(chat):
        await stop_control(client.id)
        _refused.pop(chat, None)
