"""USB-enheder i brugerens computer: forbindelsen til pc-programmet, ja'et, og en seriel port, som agentens egne programmer kan åbne.

Et ja gives altid på computeren selv og gælder én samtale og én enhed. Det håndhæves begge steder: her og i programmet.
Porten er en RFC 2217-server på 127.0.0.1 (pyserial, esptool, ESPHome), og kun processer fra den samme samtale kan forbinde.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import companion_manager as pcs
from app.auth import SESSION_COOKIE, get_ws_user, open_line, validate_token
from app.chat_manager import DATA_DIR
from app.companion_manager import Refused

router = APIRouter()

PROTO = 1
ASK_S = 300
POLL_S = 20  # så længe ét kald venter på svaret. Kommandoen spørger igen, til den selv giver op
FORGOTTEN_S = 60  # spørger agenten ikke længere, er den stoppet, og så skal spørgsmålet væk fra computeren
IDLE_S = 60 * 60
GONE_S = 10 * 60
LOST_S = 2 * 60
ROUND_S = 5
HELD_S = 300  # så tit hører programmet, at et program stadig har porten åben, også når der er stille
CHUNK = 16 * 1024
UNACKED = 256 * 1024  # så meget må være på vej til enheden, før hubben holder igen
UNREAD = 1024 * 1024  # og så meget til et program, der ikke læser
RECENT = 64 * 1024  # det seneste fra enheden, til usb monitor
SAVED = DATA_DIR / "usb-lov.json"  # en ny udgave af hubben fortsætter der, hvor den forrige slap
KINDS = ("serial", "storage")
SWITCH = "Brugeren slår det til i pc-programmet: menuen Server, »Lad agenter bruge USB på denne computer«"
ENDED = "Enheden må ikke bruges mere"
BUSY = "Enheden tager ikke imod mere lige nu. Prøv: usb reset"


class Computer(pcs.CompanionClient):
    """Et pc-program, der er forbundet for USB. Flere samtaler kan bruge hver sin enhed i den samme computer."""

    def __init__(self, ws: WebSocket, info: dict[str, Any], session: str | None) -> None:
        super().__init__(secrets.token_hex(4), ws, info, session)
        self.usable = info.get("proto") == PROTO
        self.ports: dict[int, Port] = {}
        self.early: dict[int, bytes] = {}  # det første kan komme, før svaret på »open« er læst

    @property
    def key(self) -> tuple[str, str, str]:
        return self.name, self.platform, _print_of(self.session)


class Use:
    """Et ja: denne samtale og denne enhed. Først et spørgsmål, så i brug, og undervejs måske ude af computeren eller uden forbindelse."""

    def __init__(self, chat: str, grant: str, key: tuple[str, str, str], still: Callable[[], Any]) -> None:
        self.id = secrets.token_hex(4)
        self.chat, self.grant, self.key, self.still = chat, grant, key, still
        self.computer: Computer | None = None
        self.state = "asking"  # asking, active, gone (taget ud), lost (ingen forbindelse), over
        self.changed = asyncio.Event()
        self.since = self.last = self.polled = time.time()
        self.held = time.time()  # sidst programmet fik det at vide om en åben port
        self.away = 0.0  # hvornår den blev taget ud, eller forbindelsen forsvandt
        self.wish = ""
        self.device: dict[str, Any] = {}
        self.port: Port | None = None
        self.answer: asyncio.Task[None] | None = None
        self.guard: asyncio.Task[None] | None = None

    @property
    def name(self) -> str:
        return self.key[0]

    def become(self, state: str) -> None:
        if self.state == "over":
            return
        if state in ("gone", "lost") and self.state != state:
            self.away = time.time()
        self.state = state
        self.changed.set()
        self.changed = asyncio.Event()

    async def settle(self) -> None:
        """Venter, mens forbindelsen er væk. Den kommer igen af sig selv, eller også er det slut."""
        while self.state == "lost":
            await self.changed.wait()

    async def do(self, action: str, payload: dict[str, Any] | None = None, timeout: float = 20) -> dict[str, Any]:
        await self.settle()
        if self.state == "over" or not self.computer:
            raise Refused("ended", f"{ENDED}. Bed om lov med: usb ask")
        try:
            reply = await pcs._send(self.computer, action, payload or {}, timeout, self.chat, self.grant)
        except Refused as exc:
            if exc.code in ("denied", "off") and self.computer:  # galdt det kun denne ene ting, eller er det slut på computeren?
                try:
                    await pcs._send(self.computer, "state", {}, 10, self.chat, self.grant)
                except Refused as now:
                    if now.code in ("denied", "off"):
                        await _end(self, refuse=True, tell=False)
            raise
        if self.state == "over":  # stoppet imens. Svaret hører til noget, brugeren har sagt nej til
            raise Refused("ended", ENDED)
        return reply


_computers: dict[str, Computer] = {}
_uses: dict[str, Use] = {}  # efter samtale
_refused: dict[str, float] = {}
_owed: list[dict[str, Any]] = []  # stoppet, mens computeren var væk. Den får det at vide, når den kommer igen
_loaded = False


def _print_of(session: str | None) -> str:
    return hashlib.sha256(session.encode()).hexdigest()[:24] if session else ""


def _line(text: Any, size: int) -> str:
    """Navne kommer fra selve enheden, så de må ikke kunne lave nye linjer i agentens svar."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", str(text or "")).strip()[:size]


def _device(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    kind = raw.get("kind") if raw.get("kind") in KINDS else "other"
    return {"id": _line(raw.get("id"), 120), "name": _line(raw.get("name"), 60) or "USB-enheden", "kind": kind,
            **{k: _line(raw.get(k), 60) for k in ("vid", "pid", "serial", "chip") if raw.get(k)}}


# --- Til siden og til styring.py ---

def connected() -> bool:
    return any(c.usable for c in _computers.values())


def list_computers() -> list[dict[str, Any]]:
    return [{"id": c.id, "name": c.name, "platform": c.platform, "version": c.version, "usable": c.usable} for c in _computers.values()]


def control_state() -> list[dict[str, Any]]:
    return [{"id": u.id, "kind": "usb", "name": u.name, "platform": u.key[1], "chat": u.chat, "since": int(u.since), "state": u.state,
             "device": u.device.get("name") or u.wish} for u in list(_uses.values())]


async def stop_control(uid: str) -> bool:
    use = next((u for u in _uses.values() if u.id == uid), None)
    if not use:
        return False
    await _end(use, refuse=True)
    return True


def busy() -> bool:
    """Er en agent lige nu ved at skrive til en enhed? Så venter et skift til en ny udgave, men ikke for evigt."""
    now = time.monotonic()
    return now - _wrote < 10 and now - _began < 900


_wrote = _began = -1000.0  # seneste gang, og hvornår rækken begyndte


def _writing() -> None:
    global _wrote, _began
    now = time.monotonic()
    if now - _wrote > 10:
        _began = now
    _wrote = now


# --- Det, der huskes, når hubben skifter udgave ---

_dirty = False
_writer: asyncio.Task[None] | None = None


def _save() -> None:
    """Skrives i en tråd, og kun det nyeste, så en langsom disk ikke holder hubben op."""
    global _dirty, _writer
    if not _loaded:  # en anden udgave har filen nu
        return
    _dirty = True
    if not _writer or _writer.done():
        _writer = asyncio.create_task(_write())


async def _write() -> None:
    global _dirty
    while _dirty:
        _dirty = False
        text = json.dumps({"uses": [_kept(u) for u in _uses.values() if u.state != "asking"], "owed": _owed})
        try:
            await asyncio.to_thread(_put, text)
        except OSError as exc:
            print(f"[AI-CLI-Hub] USB: kunne ikke gemme, hvad der er i brug: {exc}", flush=True)


def _put(text: str) -> None:
    tmp = SAVED.with_name(f".usb-lov.{secrets.token_hex(4)}.tmp")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
        tmp.replace(SAVED)
    finally:
        tmp.unlink(missing_ok=True)


def _kept(use: Use) -> dict[str, Any]:
    port = use.port
    return {"chat": use.chat, "grant": use.grant, "key": use.key, "device": use.device, "since": use.since, "last": use.last,
            "port": {"tcp": port.tcp, "setup": port.setup} if port else None}


_loading = asyncio.Lock()


async def load() -> None:
    """Henter det, den forrige udgave slap. Computeren forbinder selv igen om et øjeblik."""
    global _loaded
    async with _loading:
        if not _loaded:
            await _read()
            _loaded = True


async def _read() -> None:
    from app import styring

    try:
        data = json.loads(await asyncio.to_thread(SAVED.read_text, "utf-8"))
        for raw in data["uses"]:
            chat = raw["chat"]
            use = Use(chat, raw["grant"], tuple(raw["key"]), lambda chat=chat: styring.chat_for(chat))
            use.device, use.since, use.last = _device(raw["device"]), raw["since"], raw["last"]
            use.become("lost")
            _uses[chat] = use
            use.guard = asyncio.create_task(_guard(use))
            if raw.get("port"):
                use.port = Port(use, raw["port"]["setup"])
                await use.port.listen(int(raw["port"]["tcp"]))
                use.port.ready.set()
        _owed.extend(data["owed"])
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[AI-CLI-Hub] USB: kunne ikke læse, hvad der var i brug: {exc!r}", flush=True)


async def hand_over() -> None:
    """Den næste udgave tager over. Alt gemmes og slippes her, uden at brugeren skal sige ja igen."""
    global _loaded
    for use in list(_uses.values()):
        if use.state == "asking":
            await _end(use)
    if _loaded:
        _save()
        if _writer:
            await _writer
    for use in list(_uses.values()):
        _let_go(use)
    _owed.clear()
    _loaded = False


# --- Forbindelsen til pc-programmet ---

@router.websocket("/ws/usb")
async def ws_usb(ws: WebSocket) -> None:
    with open_line(ws) as gone:
        if not await asyncio.to_thread(get_ws_user, ws):
            await ws.close(code=4401)
            return
        await ws.accept()
        out = asyncio.create_task(gone.wait())
        work = asyncio.create_task(_serve(ws))
        try:
            await asyncio.wait({out, work}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (out, work):
                task.cancel()
            await asyncio.gather(out, work, return_exceptions=True)
        await _hang_up(ws, 4401 if gone.is_set() else 1000)


async def _serve(ws: WebSocket) -> None:
    computer = None
    try:
        hello = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
        session = ws.cookies.get(SESSION_COOKIE)
        await load()
        computer = Computer(ws, hello, session if validate_token(session) else None)
        for old in [c for c in _computers.values() if c.session and c.key == computer.key]:
            _forget(old)  # samme program er kommet igen, før den gamle forbindelse blev opdaget som død
            pcs._later(_hang_up(old.ws))
        _computers[computer.id] = computer
        await ws.send_text(json.dumps({"type": "registered", "id": computer.id}))
        pcs._later(_pick_up(computer))
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if raw := msg.get("bytes"):
                handle, data = int.from_bytes(raw[:4], "big"), raw[4:]
                if len(data) > CHUNK:
                    continue
                if port := computer.ports.get(handle):
                    port.arrived(data)
                elif handle in computer.early or len(computer.early) < 8:
                    computer.early[handle] = (computer.early.get(handle, b"") + data)[-RECENT:]
            elif text := msg.get("text"):
                got = json.loads(text)
                if isinstance(got, dict):
                    _heard(computer, got)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:  # noget, der ikke følger aftalen
        print(f"[AI-CLI-Hub] USB: forbindelsen til et pc-program blev lukket: {exc!r}"[:300], flush=True)
    except (OSError, RuntimeError, WebSocketDisconnect):
        pass  # lukket i den anden ende
    finally:
        if computer:
            _forget(computer)


async def _hang_up(ws: WebSocket, code: int = 1000) -> None:
    try:
        await asyncio.wait_for(ws.close(code=code), 2)
    except Exception:  # den er allerede lukket
        pass


def _forget(computer: Computer) -> None:
    if not _computers.pop(computer.id, None):
        return
    for use in list(_uses.values()):
        if use.computer is computer:
            use.computer = None
            if use.port:
                use.port.unplugged()
            if use.state != "asking":  # et spørgsmål slutter selv nedenfor
                use.become("lost")
    for fut in computer.pending.values():
        if not fut.done():
            fut.set_exception(Refused("gone", f"Forbindelsen til {computer.name} blev afbrudt"))
    _save()
    for other in _computers.values():  # den kan allerede være kommet igen
        if other.key == computer.key:
            pcs._later(_pick_up(other))


def _heard(computer: Computer, msg: dict[str, Any]) -> None:
    kind = msg.get("type")
    if kind == "response":
        fut = computer.pending.pop(str(msg.get("req_id")), None)
        if fut and not fut.done():
            fut.set_result(msg)
    elif kind == "written":
        if port := computer.ports.get(int(msg["handle"])):
            port.acked(int(msg["bytes"]))
    elif kind == "event":
        use = _uses.get(str(msg.get("chat")))
        if not use or use.computer is not computer or not secrets.compare_digest(use.grant.encode(), str(msg.get("grant")).encode()):
            return
        what = msg.get("event")
        if what == "stopped":
            pcs._later(_end(use, refuse=True, tell=False))
        elif what == "gone" and use.state == "active":
            if use.port:
                use.port.unplugged()
            use.become("gone")
        elif what == "back" and use.state == "gone":
            _plugged(use, msg.get("handle", use.port and use.port.former))


def _plugged(use: Use, handle: Any) -> None:
    """Porten er med igen med det samme, så det første, en ESP32 skriver, når den starter, ikke går tabt."""
    use.become("active")
    if use.port:
        if isinstance(handle, int):
            use.port.attach(handle)
        pcs._later(use.port.again())


async def _pick_up(computer: Computer) -> None:
    """Computeren er her igen. De ja'er, den stadig kender, fortsætter."""
    for owed in [o for o in _owed if tuple(o["key"]) == computer.key]:
        try:
            await pcs._send(computer, "stop", {}, 5, owed["chat"], owed["grant"])
        except Refused as exc:
            if exc.code in ("gone", "no_answer"):
                continue
        if owed in _owed:
            _owed.remove(owed)
            _save()
    for use in [u for u in _uses.values() if u.state == "lost" and u.key == computer.key]:
        try:
            now = await pcs._send(computer, "state", {}, 10, use.chat, use.grant)
        except Refused as exc:
            # Uden login kan to computere hedde det samme, så der er det måske bare ikke den rigtige
            if exc.code not in ("gone", "no_answer") and computer.session:
                await _end(use, refuse=True, tell=False)
            continue
        if use.state != "lost" or computer.id not in _computers:
            continue
        use.computer = computer
        if isinstance(now.get("device"), dict):
            use.device = _device(now["device"])
        if now.get("present") is False:
            use.become("gone")
        else:
            _plugged(use, now.get("handle"))
    _save()


async def close_logged_out() -> None:
    """Når der logges ud, slutter det hele. Forbindelserne lukkes bagefter af open_line."""
    out = [asyncio.create_task(_end(u)) for u in _uses.values() if u.computer and u.computer.session and not validate_token(u.computer.session)]
    if out:  # en pc, der ikke svarer, må ikke holde "Log ud" tilbage
        await asyncio.wait(out, timeout=2)


# --- Et ja, og når det er slut ---

def _let_go(use: Use) -> None:
    _uses.pop(use.chat, None)
    use.become("over")
    for task in (use.guard, use.answer):
        if task and task is not asyncio.current_task():
            task.cancel()
    if use.port:
        use.port.close()


async def _end(use: Use, refuse: bool = False, tell: bool = True) -> None:
    if _uses.get(use.chat) is not use:
        return
    computer = use.computer
    if refuse:
        _refused[use.chat] = time.time()
    _let_go(use)  # først her, så intet kan nå igennem, mens programmet får besked
    if tell and not computer:  # også længe efter: en computer, der har sovet, har ikke selv glemt det
        _owed[:] = [*_owed, {"chat": use.chat, "grant": use.grant, "key": use.key}][-20:]
    _save()
    if tell and computer:
        try:
            await pcs._send(computer, "stop", {}, 5, use.chat, use.grant)
        except Refused:
            pass


async def _guard(use: Use) -> None:
    """Slutter, når enheden ikke bliver brugt, er væk for længe, eller når samtalen er slettet eller åbnet for en gæst."""
    while use.state != "over":
        await asyncio.sleep(ROUND_S)
        now = time.time()
        if use.state == "asking":
            if now - use.polled > FORGOTTEN_S:
                return await _end(use)
        elif use.state in ("gone", "lost") and now - use.away > (GONE_S if use.state == "gone" else LOST_S):
            return await _end(use)
        if now - use.last > IDLE_S and use.state != "asking":
            if not use.port or await use.port.free():
                return await _end(use)
            use.last = now  # et program har porten åben, så den er i brug, også når der er stille
        if use.state == "active" and use.port and now - use.held >= HELD_S and not await use.port.free():
            use.held = use.last = now
            try:
                await use.do("state")
            except Refused:
                pass
        try:
            await asyncio.to_thread(use.still)
        except Refused:
            return await _end(use, refuse=True)
        except Exception as exc:  # en fil, der ikke kan læses lige nu, må ikke stoppe vagten
            print(f"[AI-CLI-Hub] USB: {exc!r}", flush=True)


def _pick(name: str) -> Computer:
    ready = [c for c in _computers.values() if c.usable]
    if not ready:
        old = "Pc-programmet på computeren er for gammelt og skal opdateres" if _computers else "Der er ingen computer, hvor agenter må bruge USB"
        raise Refused("none", f"{old}. {SWITCH}")
    if name:
        ready = [c for c in ready if name.lower() in (c.name.lower(), c.id)]
        if not ready:
            raise Refused("none", f"Der er ingen forbundet computer, der hedder {name}. Se dem med: usb list")
    if len(ready) > 1:
        raise Refused("which", f"Skriv hvilken computer med --on: {', '.join(c.name for c in ready)}")
    return ready[0]


async def ask(chat: str, title: str, args: dict[str, Any], still: Callable[[], Any]) -> dict[str, Any]:
    use = _uses.get(chat)
    if use and use.state != "asking":
        return {"already": True, **_about(use)}
    if not use:
        wish, kind = _line(args.get("wish"), 120), str(args.get("kind") or "")
        if not wish:
            raise Refused("args", "Skriv, hvad brugeren skal sætte i, f.eks.: usb ask \"ESP32 til Kamstrup-læseren\"")
        if time.time() - _refused.get(chat, 0) < pcs.AFTER_NO_S:
            raise Refused("denied", "Brugeren har lige sagt nej eller stoppet det. Skriv til brugeren i samtalen i stedet for at spørge på computeren igen")
        computer = _pick(str(args.get("on") or ""))
        if any(u.computer is computer and u.state == "asking" for u in _uses.values()):
            raise Refused("busy", f"En anden samtale er ved at spørge på {computer.name}. Prøv igen om lidt")
        use = Use(chat, secrets.token_hex(24), computer.key, still)
        use.computer, use.wish = computer, wish
        _uses[chat] = use
        use.answer = asyncio.create_task(_question(use, title, kind))
        use.answer.add_done_callback(lambda task: task.cancelled() or task.exception())  # også når ingen venter på svaret længere
        use.guard = asyncio.create_task(_guard(use))
    use.polled = time.time()
    answer = use.answer
    assert answer
    await asyncio.wait({answer}, timeout=POLL_S)
    if not answer.done():
        use.polled = time.time()
        return {"waiting": True, "name": use.name, "platform": use.key[1], "wish": use.wish}
    if answer.cancelled():
        raise Refused("ended", "Brugeren har stoppet det" if chat in _refused else "Spørgsmålet er trukket tilbage")
    answer.result()
    return _about(use)


async def _question(use: Use, title: str, kind: str) -> None:
    assert use.computer
    try:
        reply = await pcs._send(use.computer, "ask", {"title": title[:120], "wish": use.wish, "kind": kind if kind in KINDS else "", "wait_s": ASK_S}, ASK_S + 8, use.chat, use.grant)
        if not use.computer:
            raise Refused("gone", f"Forbindelsen til {use.name} er væk")
    except Refused as exc:
        await _end(use, refuse=exc.code == "denied", tell=exc.code == "no_answer")
        if exc.code == "off":
            raise Refused("off", f"USB er slået fra på {use.name}. {SWITCH}")
        raise
    use.device = _device(reply.get("device"))
    use.since = use.last = time.time()
    use.become("active")
    _save()


def _about(use: Use) -> dict[str, Any]:
    return {"name": use.name, "platform": use.key[1], "device": use.device, "state": use.state, "url": use.port.url if use.port else ""}


def _mine(chat: str) -> Use:
    use = _uses.get(chat)
    if use and use.state != "asking":
        return use
    if use:
        raise Refused("asking", "Brugeren har ikke svaret endnu. Vent videre med: usb ask")
    why = "Brugeren har stoppet det, eller tiden er gået" if time.time() - _refused.get(chat, 0) < 600 else "Denne samtale har ikke fået lov til at bruge en USB-enhed"
    raise Refused("ended", f"{why}. Bed om lov med: usb ask \"hvad du mangler\"")


# --- Porten ---

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
BINARY, GO_AHEAD, COM_PORT = 0, 3, 44
PARITY = {1: "N", 2: "O", 3: "E"}
DEFAULT = {"baud": 115200, "bits": 8, "parity": "N", "stop": 1}


class Port:
    """En åben seriel port på computeren og den lokale adresse, agentens programmer bruger."""

    def __init__(self, use: Use, setup: dict[str, Any]) -> None:
        self.use, self.setup = use, {**DEFAULT, **{k: setup[k] for k in DEFAULT if k in setup}}
        self.signals = {"dtr": True, "rts": True, "brk": False}
        self.handle: int | None = None
        self.former: int | None = None  # nummeret, før enheden blev taget ud
        self.stale = False  # indstillingerne er ændret, mens enheden var væk
        self.tcp = 0
        self.server: asyncio.Server | None = None
        self.line: asyncio.StreamWriter | None = None
        self.talk: asyncio.Task[Any] | None = None
        self.ready = asyncio.Event()  # åbnet, eller det lykkedes ikke
        self.closed = False
        self.on_way = 0
        self.room = asyncio.Event()
        self.turn = asyncio.Lock()
        self.recent, self.total, self.shown = bytearray(), 0, 0
        self.news = asyncio.Event()
        self.lost = 0

    @property
    def url(self) -> str:
        return f"rfc2217://127.0.0.1:{self.tcp}"

    async def listen(self, wanted: int = 0) -> None:
        for tcp in (wanted, 0):
            try:
                self.server = await asyncio.start_server(self._visitor, "127.0.0.1", tcp, limit=CHUNK)
                break
            except OSError:
                if not tcp:
                    raise
        assert self.server
        self.tcp = self.server.sockets[0].getsockname()[1]

    def close(self) -> None:
        self.closed = True
        self.ready.set()
        self.unplugged()
        if self.server:
            self.server.close()
        if self.line:
            self.line.close()

    def unplugged(self) -> None:
        """Det, der var på vej, når aldrig frem og bliver aldrig kvitteret."""
        if self.use.computer and self.handle is not None:
            self.use.computer.ports.pop(self.handle, None)
        self.former, self.handle = self.handle if self.handle is not None else self.former, None
        self.on_way = 0
        self.room.set()

    def attach(self, handle: int) -> None:
        computer = self.use.computer
        if self.closed or not computer:
            return
        self.unplugged()
        self.handle = handle
        computer.ports[handle] = self
        if first := computer.early.pop(handle, b""):
            self.arrived(first)

    async def again(self) -> None:
        """Enheden er sat i igen, eller forbindelsen er tilbage. Programmet har som regel selv åbnet porten."""
        async with self.turn:
            if self.closed or self.use.state != "active":
                return
            if self.handle is None:
                self.attach(_handle(await self.use.do("open", self.setup)))
            elif self.stale:
                await self.tell("config", **self.setup)
            self.stale = False

    # Fra enheden

    def arrived(self, data: bytes) -> None:
        self.total += len(data)
        self.recent += data
        if len(self.recent) > 2 * RECENT:
            del self.recent[:-RECENT]
        self.news.set()
        if self.line and not self.line.is_closing():
            if self.line.transport.get_write_buffer_size() > UNREAD:  # som på en rigtig port: læser ingen, går det tabt
                self.lost += len(data)
                return
            try:
                self.line.write(data.replace(b"\xff", b"\xff\xff"))
            except (OSError, RuntimeError):  # programmet er lige lukket
                pass

    async def unseen(self, wait: float) -> dict[str, Any]:
        """Det, agenten ikke har set endnu. Det, der ikke er plads til, nævnes."""
        self.news.clear()
        if self.shown == self.total and not self.closed:
            try:
                await asyncio.wait_for(self.news.wait(), wait)
            except asyncio.TimeoutError:
                pass
        first = self.total - len(self.recent)
        skipped, data = max(0, first - self.shown), bytes(self.recent[max(0, self.shown - first):])
        self.shown = self.total
        return {"data": base64.b64encode(data).decode(), "skipped": skipped}

    # Til enheden

    def acked(self, count: int) -> None:
        self.on_way = max(0, self.on_way - max(0, count))
        self.room.set()

    async def _until(self, limit: int) -> None:
        while self.on_way > limit and not self.closed:
            self.room.clear()
            await self.room.wait()

    async def write(self, data: bytes) -> bool:
        """Venter, når enheden er langsom. False, når det ikke kunne sendes, fordi den er ude af computeren."""
        for at in range(0, len(data), CHUNK):
            part = data[at:at + CHUNK]
            async with self.turn:
                await self.use.settle()
                await self._until(UNACKED - len(part))
                computer, handle = self.use.computer, self.handle
                if self.closed or not computer or handle is None:
                    return False
                self.on_way += len(part)
                self.use.last = time.time()
                _writing()
                try:
                    await computer.ws.send_bytes(handle.to_bytes(4, "big") + part)
                except Exception:  # forbindelsen lukkede lige nu, og det opdager _serve selv
                    return False
        return True

    async def tell(self, action: str, **payload: Any) -> dict[str, Any]:
        await self.use.settle()
        if self.handle is None:
            raise Refused("gone", "Enheden er ikke i computeren lige nu")
        return await self.use.do(action, {"handle": self.handle, **payload})

    async def configure(self, **new: Any) -> None:
        new = {k: v for k, v in new.items() if self.setup[k] != v}
        if not new:
            return
        async with self.turn:
            try:
                await asyncio.wait_for(self._until(0), 3)  # det, der er sendt, skal ud med den gamle hastighed
            except asyncio.TimeoutError:
                pass
            try:
                await self.tell("config", **new)
            except Refused as exc:
                if exc.code != "gone":
                    raise
                self.stale = True
            self.setup.update(new)

    async def signal(self, **new: bool) -> None:
        try:
            await self.tell("lines", **new)
        except Refused as exc:
            if exc.code != "gone":
                raise
        self.signals.update(new)

    # Agentens programmer

    async def _visitor(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            peer = writer.get_extra_info("peername")
            if not await asyncio.to_thread(_from_chat, peer[1], self.tcp, self.use.chat):
                return
            for _ in range(10):  # den forrige kan være ved at lukke
                if not self.line:
                    break
                await asyncio.sleep(0.1)
            if not await self.free() or self.closed:
                return
            self.line, self.talk = writer, asyncio.current_task()
            try:
                await self._talk(reader, writer)
            finally:
                self.line = self.talk = None
                self.shown = self.total  # det har programmet læst, så usb monitor begynder herfra
                self.use.last = time.time()
        except (OSError, RuntimeError, Refused):
            pass
        finally:
            writer.close()

    async def free(self) -> bool:
        """Er der plads til et program? Er det forrige lukket, mens enheden ikke tog imod, opdages det først her."""
        line, talk = self.line, self.talk
        if line and talk and not await asyncio.to_thread(_from_chat, line.get_extra_info("peername")[1], self.tcp, self.use.chat):
            talk.cancel()
            await asyncio.wait({talk}, timeout=1)
        return not self.line

    async def _talk(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        telnet, ours, theirs = Telnet(), set[int](), set[int]()

        def say(*code: int) -> None:
            writer.write(bytes((IAC, *code)))

        async def obey(order: bytes) -> None:
            answer = await self._ordered(order)
            if answer is not None:
                writer.write(bytes((IAC, SB, COM_PORT)) + answer.replace(b"\xff", b"\xff\xff") + bytes((IAC, SE)))

        while data := await reader.read(CHUNK):
            for kind, value in telnet.feed(data):
                if kind == "data":
                    await self.write(value)
                elif kind == "sub":
                    await obey(value)
                else:
                    option, known = value, value in (BINARY, GO_AHEAD, COM_PORT)
                    if kind == DO and option not in ours:
                        say(WILL if known else WONT, option)
                        ours.update({option} if known else ())
                    elif kind == WILL and option not in theirs:
                        say(DO if known else DONT, option)
                        theirs.update({option} if known else ())
                        if option == COM_PORT:  # pyserial venter på at høre det første gang uden selv at spørge
                            await obey(b"\x07")
                    elif kind == DONT and option in ours:
                        ours.discard(option)
                        say(WONT, option)
                    elif kind == WONT and option in theirs:
                        theirs.discard(option)
                        say(DONT, option)
            if writer.transport.get_write_buffer_size() > 2 * UNREAD:  # bliver ved med at spørge uden at læse svarene
                return

    async def _ordered(self, order: bytes) -> bytes | None:
        """En RFC 2217-ordre. Svaret er det, der gælder bagefter, så programmet kan se, om det lykkedes."""
        if not order:
            return None
        code, value = order[0], order[1:]
        number = int.from_bytes(value[:4], "big")
        if code == 0:
            return None if value else bytes((100,)) + b"AI CLI Hub"
        if code in (1, 2, 3, 4) and value:
            name = ("baud", "bits", "parity", "stop")[code - 1]
            wanted = {1: number if 50 <= number <= 12_000_000 else None, 2: number if 5 <= number <= 8 else None,
                      3: PARITY.get(number), 4: number if number in (1, 2) else None}[code]
            if wanted is not None:
                try:
                    await self.configure(**{name: wanted})
                except Refused:
                    pass
            now = self.setup[name]
            return bytes((100 + code,)) + (int(now).to_bytes(4, "big") if code == 1 else bytes((next(k for k, v in PARITY.items() if v == now) if code == 3 else now,)))
        if code == 5 and value:
            return bytes((105, await self._control(value[0])))
        if code == 7:
            try:
                now = await self.tell("lines")
            except Refused:
                now = {}
            return bytes((107, sum(bit for bit, name in ((16, "cts"), (32, "dsr"), (64, "ri"), (128, "cd")) if now.get(name))))
        if code in (10, 11) and value:
            return bytes((100 + code, value[0]))
        if code == 12 and value and value[0] in (1, 2, 3):
            try:
                await self.tell("purge", rx=bool(value[0] & 1), tx=bool(value[0] & 2))
            except Refused:
                pass
            if value[0] & 2:
                self.acked(self.on_way)
            return bytes((112, value[0]))
        return None

    async def _control(self, wanted: int) -> int:
        for name, first in (("brk", 4), ("dtr", 7), ("rts", 10)):
            if first <= wanted <= first + 2:
                if wanted > first:
                    try:
                        await self.signal(**{name: wanted == first + 1})
                    except Refused:
                        pass
                return first + 1 if self.signals[name] else first + 2
        return 1 if wanted <= 3 else 14  # ingen styring af strømmen, hverken ud eller ind


class Telnet:
    """Skiller data fra telnets egne koder. Det halve gemmes, til resten kommer."""

    def __init__(self) -> None:
        self.rest = b""

    def feed(self, data: bytes) -> list[tuple[Any, Any]]:
        data, self.rest = self.rest + data, b""
        out: list[tuple[Any, Any]] = []
        plain, at = bytearray(), 0
        while at < len(data):
            mark = data.find(IAC, at)
            if mark < 0:
                plain += data[at:]
                break
            plain += data[at:mark]
            code = data[mark + 1] if mark + 1 < len(data) else None
            if code == IAC:
                plain.append(IAC)
                at = mark + 2
                continue
            if code == SB:
                done = re.compile(rb"(?:[^\xff]|\xff[^\xf0])*?\xff\xf0", re.S).match(data, mark + 2)
                if not done:
                    if len(data) - mark > 1024:
                        raise Refused("args", "Programmet taler ikke RFC 2217")
                    self.rest = data[mark:]
                    break
                at, body = done.end(), data[mark + 2:done.end() - 2].replace(b"\xff\xff", b"\xff")
                found: list[tuple[Any, Any]] = [("sub", body[1:])] if body[:1] == bytes((COM_PORT,)) else []
            elif code is None or (code >= WILL and mark + 2 >= len(data)):
                self.rest = data[mark:]
                break
            elif code >= WILL:
                at, found = mark + 3, [(code, data[mark + 2])]
            else:
                at, found = mark + 2, []
            if plain:
                out.append(("data", bytes(plain)))
                plain.clear()
            out += found
        if plain:
            out.append(("data", bytes(plain)))
        return out


def _from_chat(theirs: int, ours: int, chat: str) -> bool:
    """Er det en proces fra netop den samtale, der har forbundet? Alle, der holder forbindelsen, skal have samtalens bevis i deres miljø."""
    from app import styring

    here = {"0100007F", "0000000000000000FFFF00000100007F"}
    sockets = set()
    for table in ("tcp", "tcp6"):
        try:
            rows = Path("/proc/net", table).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            cells = row.split()
            (from_ip, from_port), (to_ip, to_port) = (c.split(":") for c in cells[1:3])
            if from_ip in here and to_ip in here and int(from_port, 16) == theirs and int(to_port, 16) == ours:
                sockets.add(f"socket:[{cells[9]}]")
    sockets.discard("socket:[0]")
    holders = 0
    for proc in os.scandir("/proc") if sockets else ():
        if not proc.name.isdigit() or not _holds(proc.path, sockets):
            continue
        holders += 1
        try:
            env = dict(e.split(b"=", 1) for e in Path(proc.path, "environ").read_bytes().split(b"\0") if b"=" in e)
            own = env.get(b"AI_HUB_CHAT", b"").decode()
            if not own or not secrets.compare_digest(env.get(styring.PROOF.encode(), b""), styring.proof_for(own).encode()) or styring.chat_for(own)["id"] != chat:
                return False
        except (OSError, UnicodeDecodeError, Refused):
            return False
    return holders > 0


def _holds(proc: str, sockets: set[str]) -> bool:
    try:
        for fd in os.scandir(f"{proc}/fd"):
            try:
                if os.readlink(fd.path) in sockets:
                    return True
            except OSError:
                pass  # lukket imens
    except OSError:
        pass  # en anden brugers proces, eller den er slut
    return False


# --- Agentens kommando `usb` (usb.py) ---

def _handle(reply: dict[str, Any]) -> int:
    handle = reply.get("handle")
    if isinstance(handle, bool) or not isinstance(handle, int) or not 0 <= handle < 2 ** 32:
        raise Refused("failed", "Porten blev ikke åbnet")
    return handle


def _needs(use: Use, kind: str) -> None:
    have = use.device.get("kind")
    if have == kind:
        return
    if have == "other":
        raise Refused("kind", f"{use.device['name']} har hverken en seriel port eller filer, så hubben kan ikke bruge den direkte. "
                              "Brug et program på selve computeren med kommandoen pc (pc ask, og så pc run)")
    raise Refused("kind", f"{use.device['name']} er {'en enhed med seriel port, ikke et drev' if have == 'serial' else 'et drev og har ingen seriel port'}")


async def _open(use: Use, setup: dict[str, Any]) -> Port:
    _needs(use, "serial")
    await _present(use)
    if port := use.port:
        await port.ready.wait()  # måske er et andet kald ved at åbne den
        if use.port is not port:
            raise Refused("failed", "Porten blev ikke åbnet")
        await port.configure(**setup)
        return port
    port = Port(use, setup)
    use.port = port  # sat før der ventes, så to samtidige kald ikke åbner hver sin
    try:
        async with port.turn:
            port.attach(_handle(await use.do("open", port.setup)))
            await port.listen()
        port.ready.set()
    except BaseException:
        if use.port is port:
            use.port = None
        port.close()
        raise
    _save()
    return port


async def _present(use: Use) -> None:
    """En ESP32 er væk et øjeblik, hver gang den starter forfra."""
    end = time.monotonic() + 8
    while use.state == "gone" and time.monotonic() < end:
        try:
            await asyncio.wait_for(use.changed.wait(), max(0.1, end - time.monotonic()))
        except asyncio.TimeoutError:
            break
    if use.state == "gone":
        raise Refused("gone", f"{use.device['name']} er ikke i {use.name} lige nu. Bed brugeren om at sætte den i igen")


async def _patient(work: Any, seconds: float, text: str) -> Any:
    try:
        return await asyncio.wait_for(work, seconds)
    except asyncio.TimeoutError:
        raise Refused("stuck", text)


def _setup(args: dict[str, Any]) -> dict[str, Any]:
    if args.get("baud") is None:
        return {}
    baud = int(args["baud"])
    if not 50 <= baud <= 12_000_000:
        raise Refused("args", "Hastigheden skal være et tal, f.eks. 115200")
    return {"baud": baud}


async def run(chat: str, title: str, action: str, args: dict[str, Any], still: Callable[[], Any]) -> dict[str, Any]:
    """Et kald fra agenten. Hvem der spørger, er allerede tjekket i styring.py."""
    await load()
    if action == "list":
        mine = _uses.get(chat)
        return {"computers": list_computers(), "mine": _about(mine) if mine and mine.state != "asking" else None}
    if action == "ask":
        return await ask(chat, title, args, still)
    if action == "stop":
        if mine := _uses.get(chat):
            await _end(mine)
        return {}
    if action == "tool":
        return await asyncio.to_thread(_tool)
    use = _mine(chat)
    use.last = time.time()
    if action == "state":
        return {**_about(use), "taken": bool(use.port and not await use.port.free())}
    if action == "open":
        port = await _patient(_open(use, _setup(args)), 40, BUSY)
        return {**_about(use), "baud": port.setup["baud"], "taken": not await port.free()}
    if action == "read":
        port = await _patient(_open(use, _setup(args)), 40, BUSY)
        return await port.unseen(max(0.0, min(15.0, float(args.get("wait") or 0))))
    if action == "send":
        data = _bytes(args)
        port = await _patient(_open(use, _setup(args)), 40, BUSY)
        if not await _patient(port.write(data), 30, BUSY):
            raise Refused("gone", "Enheden forsvandt, før det var sendt")
        return {}
    if action == "reset":
        mode = "boot" if args.get("mode") == "boot" else "run"
        port = await _patient(_open(use, {}), 40, BUSY)
        await port.tell("reset", mode=mode)
        await _present(use)
        return _about(use)
    path = str(args.get("path") or "")
    if action in ("ls", "rm", "mkdir", "get", "put", "stat", "mv"):
        _needs(use, "storage")
        await _present(use)
    if action == "ls":
        items = (await use.do("ls", {"path": path}, 60)).get("items")
        return {"items": [{"name": _line(i.get("name"), 255), "dir": i.get("dir") is True, "size": int(i.get("size") or 0), "mtime": int(i.get("mtime") or 0)}
                          for i in (items if isinstance(items, list) else [])[:5000] if isinstance(i, dict)]}
    if action == "stat":
        reply = await use.do("stat", {"path": path}, 60)
        return {"name": _line(reply.get("name") or path.rstrip("/").rsplit("/", 1)[-1], 255), "dir": reply.get("dir") is True,
                "size": int(reply.get("size") or 0), "mtime": int(reply.get("mtime") or 0)}
    if action == "mv":
        target = str(args.get("target") or "")
        if not path or not target:
            raise Refused("args", "Skriv både gammel og ny sti")
        await use.do("mv", {"path": path, "target": target}, 60)
        return {}
    if action in ("rm", "mkdir"):
        await use.do(action, {"path": path}, 60)
        return {}
    if action == "get":
        reply = await use.do("read", {"path": path, "offset": max(0, int(args.get("offset") or 0)), "length": UNACKED}, 90)
        return {"data": str(reply.get("data") or ""), "size": int(reply.get("size") or 0), "eof": reply.get("eof") is True}
    if action == "put":
        data = _bytes(args)
        _writing()
        await use.do("write", {"path": path, "offset": max(0, int(args.get("offset") or 0)), "data": base64.b64encode(data).decode(),
                               "truncate": args.get("truncate") is True, "done": args.get("done") is True}, 90)
        return {}
    if action == "eject":
        _needs(use, "storage")
        await use.do("eject", {}, 60)
        return {}
    raise Refused("args", "Kommandoen kendes ikke. Se: usb help")


def _bytes(args: dict[str, Any]) -> bytes:
    try:
        data = base64.b64decode(str(args.get("data") or ""), validate=True)
    except binascii.Error:
        raise Refused("args", "Indholdet kunne ikke læses")
    if len(data) > UNACKED:
        raise Refused("args", "Det er for meget på én gang")
    return data


# --- esptool, til usb flash. Den hentes først, når nogen skal bruge den ---

TOOL = DATA_DIR / "vendor" / "esptool-5.7.0"
_fetching = threading.Lock()
_trouble = ""


def _tool() -> dict[str, Any]:
    global _trouble
    python = TOOL / "venv/bin/python"
    if python.is_file():
        return {"python": str(python)}
    if _trouble:
        why, _trouble = _trouble, ""
        raise Refused("tool", why)
    if _fetching.acquire(blocking=False):
        threading.Thread(target=_fetch_tool, daemon=True).start()
    return {"fetching": True}


def _fetch_tool() -> None:
    """Lægges et andet sted først, så et afbrudt forsøg aldrig ligner et færdigt."""
    global _trouble
    part = TOOL.with_name(f"{TOOL.name}.{secrets.token_hex(3)}.henter")
    try:
        for old in TOOL.parent.glob(f"{TOOL.name}.*.henter"):
            if time.time() - old.stat().st_mtime > 3600:
                shutil.rmtree(old, ignore_errors=True)
        part.mkdir(parents=True)
        python = part / "venv/bin/python"
        subprocess.run([sys.executable, "-m", "venv", str(part / "venv")], check=True, capture_output=True, timeout=120)
        subprocess.run([python, "-m", "pip", "install", "-q", "--no-cache-dir", "--disable-pip-version-check", "--require-hashes", "-r", Path(__file__).with_name("esptool_requirements.txt")],
                       check=True, capture_output=True, timeout=600)
        subprocess.run([python, "-I", "-m", "esptool", "version"], check=True, capture_output=True, timeout=60)
        if not TOOL.exists():  # to udgaver af hubben kan hente samtidig
            part.rename(TOOL)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[AI-CLI-Hub] esptool kunne ikke hentes: {(getattr(exc, 'stderr', b'') or repr(exc))[-800:]!r}", flush=True)
        _trouble = "esptool kunne ikke hentes. Har hubben forbindelse til nettet? Prøv igen om lidt"
    finally:
        shutil.rmtree(part, ignore_errors=True)
        _fetching.release()
