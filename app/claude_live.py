"""Hubbens Claude-samtaler i Claude-appen.

En samtale, der er startet i hubben, står også i appen, og man kan skrive i den begge steder. Derfor kører Claude videre,
når svaret er færdigt, koblet på appen. Er samtalen startet i appen, kobles hubben kun på, mens den svarer.
Kan appen ikke nås, virker samtalen som altid i hubben.
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import threading
import time
import uuid
import weakref
from pathlib import Path
from typing import Any

from app import accounts, afvist, flow, handover, programs, ram_guard, spar, spoerg
from app.helpers import Helpers

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
SETTINGS_FILE = DATA_DIR / "app_sync.json"
FIRST = "claude-primary"
MAX_OPEN = 4  # de nyeste samtaler holdes åbne. Hver fylder 50-100 MB
KEEP_S = 24 * 3600
SILENT_S = 60  # så længe ventes der på svaret, når Claude har sagt, at beskeden er færdig
SETTLE_S = 8  # så længe må Claude være om at gå i gang med en besked, der kom, mens den svarede
# Så længe må noget i baggrunden være tavst, før det ikke længere holder samtalen åben. En kommando kan være en server, der aldrig slutter.
BACKGROUND_S = 24 * 3600
WAKED_S = 1800  # det samme, når Claude selv er gået i gang uden noget i baggrunden
COMMAND_S = 12 * 3600
OLD_COMMAND_S = 3 * 3600  # i en udgave, der er afløst. Så længe den kører, kan hubben ikke opdateres igen
COMMAND_WAIT_S = 600  # så længe venter en ny besked på en kommando, når der skal en ny Claude til
_LIMIT = 64 * 1024 * 1024

_live: dict[str, "_Live"] = {}
# Kun én ad gangen må starte Claude på en samtale. Ellers kunne et svar og _tend starte hver sin.
_starting: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
_fails: dict[str, float] = {}
_sessions_lock = threading.Lock()
_sessions: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}  # de filer, Claude selv skriver om det, den har åbent
_loop_task: asyncio.Task[Any] | None = None


# --- Indstilling ---

def enabled() -> bool:
    try:
        return bool(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")).get("claude", True))
    except (OSError, ValueError, AttributeError):
        return True


async def set_enabled(on: bool) -> None:
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"claude": bool(on)}), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)
    if not on:
        await close_idle()


# --- Filer, Claude selv skriver ---

def _config(env: dict[str, str]) -> Path:
    return Path(env.get("CLAUDE_CONFIG_DIR") or Path(env.get("HOME") or Path.home()) / ".claude")


def _transcript(config: Path, sid: str) -> Path | None:
    return next(iter((config / "projects").glob(f"*/{sid}.jsonl")), None) if sid else None


def _size(path: Path | None) -> int:
    try:
        return path.stat().st_size if path else 0
    except OSError:
        return 0


def file_end(chat: dict[str, Any]) -> int:
    """Hvor langt samtalens fil er nået nu. Det, der står før, er allerede i hubben."""
    from app.chat_manager import _claude_env

    account = chat["app"].get("account") or FIRST
    key = "chat_sessions" if chat.get("last_surface") == "chat" else "provider_sessions"
    return _size(_transcript(_config(_claude_env(account, dict(os.environ))), (chat.get(key) or {}).get(account) or ""))


def _known_to_app(path: Path | None) -> bool:
    if not path:
        return False
    try:
        with path.open("rb") as f:
            return any(b'"bridge-session"' in line for line in f)
    except OSError:
        return False


def _start_ticks(pid: int) -> str:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()
        return "" if fields[0] == "Z" else fields[19]  # Z: stoppet, men ikke ryddet op endnu
    except (OSError, IndexError):
        return ""


def open_elsewhere(config: Path, sid: str) -> dict[str, Any] | None:
    """Kører samtalen allerede i en anden Claude, f.eks. fordi den er åben i appen?"""
    own = {live.proc.pid for live in _live.values() if live.proc}
    for f in (config / "sessions").glob("*.json") if sid else ():
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = int(d.get("pid") or f.stem) if str(d.get("pid") or f.stem).isdigit() else 0
        ticks = _start_ticks(pid)
        # Der ligger filer fra tidligere containere. Nummeret kan være genbrugt af et andet program.
        if d.get("sessionId") == sid and pid not in own and ticks and str(d.get("procStart") or ticks) == ticks:
            return d
    return None


def working_elsewhere() -> dict[str, dict[str, Any]]:
    """Samtaler, som en Claude uden for hubben (appen eller en terminal) er i gang med lige nu. Nøglen er samtalens id hos Claude."""
    global _sessions
    found: dict[str, dict[str, Any]] = {}
    own = {live.proc.pid for live in list(_live.values()) if live.proc}
    with _sessions_lock:
        prev = dict(_sessions)
    seen: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
    for config in accounts.homes("claude"):
        for f in (config / "sessions").glob("*.json"):
            try:  # der ligger tit flere hundrede. Kun de ændrede læses igen
                st, key = f.stat(), str(f)
                hit = prev.get(key)
                d = hit[1] if hit and hit[0] == (st.st_mtime_ns, st.st_size) else json.loads(f.read_text(encoding="utf-8"))
                seen[key] = ((st.st_mtime_ns, st.st_size), d)
                if d.get("status") != "busy":
                    continue
                pid = int(d.get("pid") or f.stem)
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            ticks = _start_ticks(pid)
            if pid not in own and ticks and str(d.get("procStart") or ticks) == ticks:
                found[str(d.get("sessionId"))] = {**d, "config": str(config)}
    with _sessions_lock:
        _sessions = seen
    for live in list(_live.values()):  # skrevet i appen til en Claude, hubben selv holder åben
        if live.sid and live.current and live.current not in live.mine:
            found[live.sid] = {"status": "busy", "config": str(live.config)}
    return found


# --- Én Claude, der kører ---

class _Lines:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    async def readline(self) -> bytes:
        return await self.queue.get()


class Turn:
    """Ét svar. Ser ud som et program, der kører og stopper, så resten af hubben ikke skal kende forskel."""

    stdin = None

    def __init__(self, live: "_Live", text: str) -> None:
        self.live = live
        self.text = text
        self.id = str(uuid.uuid4())
        self.stdout = _Lines()
        self.stderr = _Lines()
        self.returncode: int | None = None
        self.ended = asyncio.Event()
        self.in_app = False  # Claude-appen er gået videre med samtalen, og svaret kommer derfra
        self.died = False  # Claude gik selv ned midt i det

    @property
    def pid(self) -> int:
        return self.live.proc.pid if self.live.proc else 0

    def finish(self, code: int, error: str = "") -> None:
        if self.returncode is not None:
            return
        self.returncode = code
        if error:
            self.stderr.queue.put_nowait(error.encode())
        self.stderr.queue.put_nowait(b"")
        self.stdout.queue.put_nowait(b"")
        self.ended.set()

    async def wait(self) -> int:
        await self.ended.wait()
        return self.returncode or 0

    def terminate(self) -> None:
        if self.returncode is None:
            self.finish(-15)
            self.live.interrupt(self)

    kill = terminate


class _Live:
    def __init__(self, chat_id: str, account: str, args: list[str], cwd: str, env: dict[str, str], sid: str) -> None:
        self.chat_id, self.account, self.args, self.cwd, self.env, self.sid = chat_id, account, args, cwd, env, sid
        self.config = _config(env)
        self.proc: asyncio.subprocess.Process | None = None
        self.turn: Turn | None = None
        self.mine: set[str] = set()  # beskeder, hubben selv har sendt
        self.current = ""  # beskeden, Claude svarer på nu
        self.sent: dict[str, dict[str, Any]] = {}  # skrevet i hubben, mens svaret var i gang. Claude har dem, men har ikke læst dem endnu
        self.back: set[str] = set()  # taget tilbage, fordi svaret før dem blev afvist
        self.read: set[str] = set()  # numrene på dem, Claude har læst. Køen kan være lidt bagefter
        self.settling: asyncio.Task[None] | None = None
        self.queued: set[str] = set()  # beskeder, der venter på, at Claude bliver færdig med den forrige
        self.inserted: set[str] = set()  # skrevet i appen, mens hubbens svar var i gang. Claude tager dem med i samme svar
        self.fetching = asyncio.Lock()
        self.idle = asyncio.Event()
        self.idle.set()
        self.later: list[str] = []  # valg, der venter på, at svaret bliver færdigt
        self.after_work = False  # later venter også på arbejdet i baggrunden
        self.helpers = Helpers()
        self.closing = False
        self.ours = True  # startet i hubben, så hubben passer den, også når der skrives i appen
        self.keep = True
        self.cost = 0.0
        self.errors: list[str] = []
        self.used = time.time()
        self.free = spoerg.mode_of(args) == "auto"  # startet med lov til alt
        self.offset: int | None = None  # None: stedet kendes ikke. 0: en ny fil, hvor alt mangler
        self.tasks: list[asyncio.Task[Any]] = []
        self.background: list[dict[str, Any]] = []  # agenter og kommandoer, der arbejder videre efter svaret
        self.alone = False  # en planlagt opgave: ingen sidder klar til at svare
        self.refused = False  # Claude tog ikke imod et valg, så den startes forfra ved næste besked
        self.grace = 0.0  # Claude samler selv op, når de er færdige. Så længe ventes der på, at den går i gang
        self.heard = time.time()
        self.waked = False  # Claude er selv gået i gang, f.eks. fordi en agent i baggrunden blev færdig
        self.how: dict[str, Any] | None = None  # sådan fortsættes det seneste svar, hvis hubben går ned (resume.py)
        self.behind: dict[str, Any] | None = None  # det samme, når det står på disken
        self.guest = ""  # gæsten bag det seneste svar. Tom, når det er ejeren
        self.whose: dict[str, str] = {}  # det samme for hver opgave i baggrunden
        self.before: tuple[dict[str, Any] | None, set[str]] = (None, set())  # det forrige svar, og det, der var i baggrunden, da det nye begyndte

    def at_work(self) -> bool:
        """Er der stadig noget i gang, selv om svaret er færdigt? Så må den ikke lukkes."""
        if not self.proc or self.proc.returncode is not None:
            return False
        now = time.time()
        silent = now - self.heard
        command_s = COMMAND_S if handover.is_active() else OLD_COMMAND_S
        return (
            bool(spoerg.waiting(self.chat_id))
            or now < self.grace
            or (bool(self.background) and silent < (command_s if self.only_commands() else BACKGROUND_S))
            or (self.waked and silent < WAKED_S)
        )

    def doze(self) -> None:
        """Claude gik selv i gang, men er blevet tavs uden at melde sig færdig. Ellers ville den næste besked vente på den for altid."""
        if self.waked and not self.background and time.time() - self.heard >= WAKED_S:
            self.waked = False
            self.rest()

    def only_commands(self) -> bool:
        """Ingen agenter. En kommando kan være en server, der aldrig bliver færdig."""
        return not self.waked and all(t.get("task_type") == "local_bash" for t in self.background)

    def _tasks(self) -> set[str]:
        return {str(t.get("task_id") or "") for t in self.background} - {""}

    def begins(self, how: dict[str, Any] | None) -> None:
        """Et nyt svar går i gang. Stoppes det, er det forrige svars agenter stadig i gang og skal ikke glemmes."""
        self.before, self.how, self.guest = (self.how, self._tasks()), how, (how or {}).get("guest") or ""

    def remember(self) -> None:
        """Husker på disken, at der er agenter i gang efter svaret, så arbejdet kan fortsætte, hvis hubben går ned."""
        behind = self.how if self.how and self.at_work() else None
        if self.closing or behind == self.behind:
            return
        from app.chat_manager import save_changes
        self.behind = behind
        try:
            save_changes(self.chat_id, {"behind": behind})
        except OSError as exc:
            print(f"[AI-CLI-Hub] Arbejdet i baggrunden kunne ikke huskes: {exc}", flush=True)

    def stop_background(self, guest: str | None = None) -> None:
        """Brugeren vil have det stoppet, så det skal heller ikke fortsætte senere. guest: kun det, den gæst satte i gang."""
        if guest in (None, (self.how or {}).get("guest")):
            self.how = None
            self.remember()
        for task in self._tasks() if guest is None else self.of(guest):
            self.ask("hjaelper", {"subtype": "stop_task", "task_id": task})

    def of(self, guest: str) -> set[str]:
        return {t for t in self._tasks() if self.whose.get(t) == guest}

    def same(self, account: str, args: list[str], cwd: str, sid: str) -> bool:
        return not self.closing and not self.refused and (self.account, self.args, self.cwd, self.sid) == (account, args, cwd, sid)

    async def start(self, title: str, bridge: str = "") -> None:
        cmd = [*self.args, *(["--resume", self.sid] if self.sid else [])]
        self.proc = await asyncio.create_subprocess_exec(
            *ram_guard.spare(cmd), cwd=self.cwd, env=self.env, limit=_LIMIT, start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        self.tasks = [asyncio.create_task(self._read()), asyncio.create_task(self._read_errors())]
        self._send({"type": "control_request", "request_id": "start", "request": {"subtype": "initialize"}})
        self._send({"type": "control_request", "request_id": "app", "request": {
            "subtype": "remote_control", "enabled": True, "name": title[:80] or "Samtale", "keep_session_on_exit": True,
            **({"reattach_session_id": bridge} if bridge else {}),
        }})

    def _send(self, message: dict[str, Any]) -> None:
        if self.proc and self.proc.stdin and not self.proc.stdin.is_closing():
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")

    def ask(self, name: str, request: dict[str, Any]) -> None:
        self._send({"type": "control_request", "request_id": f"{name}-{uuid.uuid4().hex}", "request": request})

    def say(self, turn: Turn) -> None:
        self.turn = turn
        self.mine.add(turn.id)
        self.alone = spoerg.planned(self.chat_id)
        self.idle.clear()
        self.used = time.time()
        self._send({"type": "user", "uuid": turn.id, "message": {"role": "user", "content": [{"type": "text", "text": turn.text}]},
                    "parent_tool_use_id": None, "session_id": ""})

    def slip(self, item: dict[str, Any], text: str) -> None:
        """Sender en besked ind i det svar, der er i gang. Claude læser den, så snart det trin, den er ved, er færdigt."""
        uid = str(uuid.uuid4())
        self.mine.add(uid)
        self.sent[uid] = item
        self._send({"type": "user", "uuid": uid, "message": {"role": "user", "content": [{"type": "text", "text": text}]},
                    "parent_tool_use_id": None, "session_id": "", "priority": "next"})

    def recall(self, message_id: str = "") -> None:
        """Tager en besked tilbage, som Claude ikke har læst endnu. Uden nummer: dem alle."""
        for uid in [u for u, item in self.sent.items() if message_id in ("", item["id"])]:
            del self.sent[uid]
            self.ask("tilbage", {"subtype": "cancel_async_message", "message_uuid": uid})

    async def _settle(self, turn: Turn) -> None:
        """Svaret er færdigt, men Claude har beskeder, den ikke har læst. Går den ikke i gang med dem, sender køen dem i stedet."""
        await asyncio.sleep(SETTLE_S)
        if self.turn is turn and not self.current:
            self.recall()
            self.turn = None
            turn.finish(0)
            self.rest()

    async def _unanswered(self, turn: Turn) -> None:
        """Claude har lagt beskeden fra sig. Kommer svaret ikke lige efter, ville samtalen ellers stå og arbejde for altid."""
        while (left := self.heard + SILENT_S - time.time()) > 0:
            await asyncio.sleep(left)
        if self.turn is turn and not self.current:
            self.turn = None
            turn.finish(0)
            self.rest()

    def interrupt(self, turn: Turn) -> None:
        self.recall()  # ellers begyndte den på dem, når den er stoppet
        if self.turn is turn:
            self.turn = None
            how, tasks = self.before
            self.how = how if tasks & self._tasks() else None  # kun dette svar er stoppet, ikke agenterne fra det forrige
            self.remember()
        self._send({"type": "control_request", "request_id": f"stop-{turn.id}", "request": {"subtype": "interrupt"}})
        spoerg.drop(self)
        self.tasks.append(asyncio.create_task(self._stop_if_stuck()))

    def patience(self, seconds: int) -> int:
        """Lukkes Claude helt, dør agenterne i baggrunden også. Derfor får den længere tid til at stoppe selv."""
        return 60 if self.background else seconds

    async def _stop_if_stuck(self) -> None:
        try:
            await asyncio.wait_for(self.idle.wait(), self.patience(6))
        except asyncio.TimeoutError:
            await self.close(force=True)

    async def _read(self) -> None:
        assert self.proc and self.proc.stdout
        while True:
            try:
                raw = await self.proc.stdout.readline()
            except ValueError:  # en linje, der er længere end grænsen
                continue
            if not raw:
                break
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if isinstance(ev, dict):
                try:
                    self._event(ev, raw)
                except Exception as exc:  # ellers ville svaret stå som i gang for altid
                    print(f"[AI-CLI-Hub] En linje fra Claude kunne ikke bruges: {exc!r}", flush=True)
        code = await self.proc.wait()
        spoerg.drop(self)
        if self.turn or self.current in self.mine:  # hubbens eget svar, som blev afbrudt
            self.moved(_size(_transcript(self.config, self.sid)) or None)
        self.idle.set()
        if _live.get(self.chat_id) is self:
            _live.pop(self.chat_id)
        if self.turn:
            if not self.closing and self.behind:  # svaret, der gik ned, fortsætter i samme samtale og ved, at agenterne også stoppede
                self.how = None
                self.remember()
            await asyncio.sleep(0.1)  # den sidste fejltekst skal nå med
            self.turn.died = not self.closing
            self.turn.finish(code or 1, "".join(self.errors)[-1500:] or "Claude stoppede, før svaret var færdigt")
            self.turn = None
        elif not self.closing:
            _fails[self.chat_id] = time.time()
            if self.behind:  # Claude gik ned, mens agenterne arbejdede
                from app import resume
                from app.chat_manager import save_changes
                if again := resume.plan(self.behind, "crash"):
                    save_changes(self.chat_id, {"behind": None, "resume": again})
                else:
                    resume.lost(self.chat_id, self.behind)

    async def _read_errors(self) -> None:
        assert self.proc and self.proc.stderr
        while True:
            try:
                raw = await self.proc.stderr.readline()
            except ValueError:
                continue
            if not raw:
                return
            self.errors = [*self.errors, raw.decode("utf-8", "replace")][-40:]

    def moved(self, offset: int | None) -> None:
        """Så langt er samtalens fil med i hubben. Huskes også på disken, så intet hentes to gange efter en genstart."""
        if offset == self.offset:
            return
        self.offset = offset
        if self.ours:
            from app.chat_manager import save_changes
            try:
                save_changes(self.chat_id, {"app_offset": offset})
            except OSError as exc:
                print(f"[AI-CLI-Hub] Samtalens plads kunne ikke gemmes: {exc}", flush=True)

    def _answer_end(self, path: Path | None) -> int:
        """Hvor det færdige svar slutter i filen. Claude kan allerede være begyndt på den næste besked fra appen, og den hentes for sig."""
        if path and self.queued:
            try:
                with path.open("rb") as f:
                    f.seek(self.offset or 0)
                    new = f.read()
            except OSError:
                new = b""
            found = [at for uid in self.queued if (at := new.find(f'"uuid":"{uid}"'.encode())) >= 0]
            if found:
                return (self.offset or 0) + new.rfind(b"\n", 0, min(found)) + 1
        return _size(path)

    def _event(self, ev: dict[str, Any], raw: bytes) -> None:
        kind = ev.get("type")
        self.heard = time.time()
        if kind in ("control_request", "control_cancel_request"):
            spoerg.heard(self, ev)
            return
        if kind == "system" and ev.get("permissionMode"):
            spoerg.mode_seen(self, str(ev["permissionMode"]))
        if kind == "system" and ev.get("subtype") == "background_tasks_changed":
            had, self.background = self.background, [t for t in ev.get("tasks") or [] if isinstance(t, dict)]
            self.whose = {t: self.whose.get(t, self.guest) for t in self._tasks()}
            if had and not self.background:
                self.grace = self.heard + 120
            if self.turn is None:
                self.remember()
        elif kind == "result":
            self.grace = 0.0
            self.waked = False
            if self.turn and self.turn.id in self.queued and not self.current:
                self.helpers.see(ev)
                return  # Claude nåede selv at gå i gang, lige før beskeden kom. Svaret på den er ikke begyndt endnu
        elif self.grace and self.turn is None:
            self.grace = self.heard + 120
        if kind == "control_response":
            res = ev.get("response") or {}
            if res.get("request_id") == "app":
                _remember(self, res)
            elif str(res.get("request_id")).startswith("valg-") and res.get("subtype") != "success":
                self.refused = True
            return
        if kind == "command_lifecycle":
            command = str(ev.get("command_uuid") or "")
            if ev.get("state") == "queued":
                self.queued.add(command)
            else:
                self.queued.discard(command)
            if ev.get("state") == "started" and command in self.sent:
                item = self.sent.pop(command)
                self.read.add(item["id"])
                if self.settling:
                    self.settling.cancel()
                if self.turn:
                    self.turn.stdout.queue.put_nowait(json.dumps({"type": "hub_said", "item": item}).encode())
                if not self.current:  # svaret var lige blevet færdigt, så det fortsætter med beskeden
                    self.current = command
                    self.idle.clear()
            elif ev.get("state") == "started" and self.current in self.mine and command in self.mine and command != self.current and self.turn:
                pass  # taget tilbage for sent
            elif ev.get("state") == "started" and self.current in self.mine and command != self.current:
                self.inserted.add(command)
            elif ev.get("state") == "started":
                self.current = command
                if command in self.back:  # den nåede at gå i gang med den. Beskeden ligger i køen og må ikke blive lavet to gange
                    self._send({"type": "control_request", "request_id": f"stop-{command}", "request": {"subtype": "interrupt"}})
                if command not in self.mine:  # ejeren skriver selv i Claude-appen
                    self.guest = ""
                self.idle.clear()
            elif ev.get("state") != "queued" and command == self.current:  # stoppet uden et svar
                self.current = ""
                self.waked = False
                if self.turn and command in self.mine:
                    self.tasks.append(asyncio.create_task(self._unanswered(self.turn)))
                self.rest()
            return
        self.helpers.see(ev)
        foreign = bool(self.current) and self.current not in self.mine
        if kind == "system" and ev.get("subtype") == "init" and ev.get("session_id"):
            old, self.sid = self.sid, str(ev["session_id"])
            if foreign and old and old != self.sid:
                self.offset = 0
                _new_session(self, old)
        if kind == "system" and ev.get("subtype") == "init" and self.turn is None and not self.current:
            self.waked = True
            self.idle.clear()  # en besked fra hubben venter, til den er færdig
        turn = None if foreign else self.turn
        if kind != "result":
            if turn:
                turn.stdout.queue.put_nowait(raw)
            return
        # Claude tæller prisen op for hele tiden, den har kørt. Hubben viser prisen for hvert svar.
        total = float(ev.get("total_cost_usd") or 0)
        ev["total_cost_usd"], self.cost = max(0.0, total - self.cost), total
        stopped, self.current = self.current in self.mine, ""
        self.used = time.time()
        if turn and self.sent and ev.get("is_error") and afvist.reason(f"{ev.get('result')} {ev.get('api_error_status') or ''}"):
            self.back |= set(self.sent)
            self.recall()  # de ville blive afvist på samme måde, så de bliver i køen
        if turn or stopped:  # efter et tryk på stop er der ingen turn, og det halve svar er allerede gemt
            if turn and self.sent:  # den går selv videre med det, brugeren skrev imens, og det hører til samme svar
                turn.stdout.queue.put_nowait(json.dumps(ev).encode())
                path, start = _transcript(self.config, self.sid), self.offset or 0
                self.moved(self._answer_end(path) or None)
                if self.inserted:
                    self.tasks.append(asyncio.create_task(_fetch_inserted(self, None, path, start, self.offset or 0, self.inserted)))
                    self.inserted = set()
                self.settling = asyncio.create_task(self._settle(turn))
                self.tasks.append(self.settling)
                return
            self.turn = None
            if turn:
                turn.stdout.queue.put_nowait(json.dumps(ev).encode())
            path, start = _transcript(self.config, self.sid), self.offset or 0
            self.moved(self._answer_end(path) or None)  # nu, for om lidt kan der stå mere i filen
            if self.inserted:
                self.tasks.append(asyncio.create_task(_fetch_inserted(self, turn, path, start, self.offset or 0, self.inserted)))
                self.inserted = set()
                return
            if turn:
                turn.finish(0)
        else:
            self.tasks.append(asyncio.create_task(_fetch(self)))
            return  # først når beskeden fra appen er hentet, må hubben sende en ny
        self.rest()

    def rest(self) -> None:
        self.tasks = [t for t in self.tasks if not t.done()]
        if self.turn is None and not self.current and not self.waked:
            self.idle.set()
            if self.later and not (self.after_work and self.background):
                _switch(self, self.later)
        self.remember()
        if not self.keep or not handover.is_active():
            self.tasks.append(asyncio.create_task(self._close_when_done()))

    async def _close_when_done(self) -> None:
        """Agenter i baggrunden skal have lov at blive færdige, og Claude skal nå at skrive, hvad de fandt."""
        while self.at_work() or not self.idle.is_set():  # det sidste, den skrev, skal også nå at blive hentet
            await asyncio.sleep(1)
        self.remember()
        # Er der kommet en ny besked imens, lukkes der efter den i stedet.
        if self.turn is None and not self.current and not self.closing and (not self.keep or not handover.is_active()):
            await self.close()

    async def close(self, force: bool = False) -> None:
        """Lukker pænt, så samtalen bliver stående i appen."""
        if self.proc and self.proc.returncode is not None:  # gået ned lige nu. Så klarer _read resten
            if _live.get(self.chat_id) is self:
                _live.pop(self.chat_id)
            return
        self.remember()  # er alt færdigt, skal det ikke stå på disken mere
        if self.behind and not self.closing and not handover.leaving():
            from app import resume
            resume.lost(self.chat_id, self.behind)
        self.closing = True
        if _live.get(self.chat_id) is self:
            _live.pop(self.chat_id)
        proc = self.proc
        if not proc:
            return
        if force:
            programs.stop(proc)
        elif proc.stdin:
            proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 8)
        except asyncio.TimeoutError:
            programs.stop(proc)
            try:
                await asyncio.wait_for(proc.wait(), programs.GRACE_S + 3)
            except asyncio.TimeoutError:
                await asyncio.to_thread(programs.send, programs.family(proc.pid), signal.SIGKILL)
                await proc.wait()


# --- Samtalens fil i hubben ---

def _remember(live: _Live, res: dict[str, Any]) -> None:
    from app.chat_manager import save_changes

    if res.get("subtype") != "success":
        live.keep = False  # appen er ikke med, så der er ingen grund til at holde den åben
        print(f"[AI-CLI-Hub] Samtalen kunne ikke vises i Claude-appen: {str(res.get('error') or '')[:200]}", flush=True)
        if live.turn is None:
            live.tasks.append(asyncio.create_task(live.close()))
        return
    body = res.get("response") or {}
    save_changes(live.chat_id, {"app": {
        "url": str(body.get("session_url") or ""), "account": live.account, "args": live.args, "cwd": live.cwd, "mine": live.ours,
    }})


def _new_session(live: _Live, old: str) -> None:
    """Samtalen blev ryddet i appen med /clear. Hubben skal fortsætte i den nye og ikke hente den gamle frem igen."""
    from app.chat_manager import CHAT_LOCK, load_chat, save_changes

    with CHAT_LOCK:
        chat = load_chat(live.chat_id) or {}
        changes = {key: {**chat[key], live.account: live.sid} for key in ("provider_sessions", "chat_sessions") if (chat.get(key) or {}).get(live.account) == old}
        uids = [f"{live.account}:{sid}" for sid in (old, live.sid)]
        save_changes(live.chat_id, {**changes, "app_offset": 0, "app_new": live.sid, "owned_uids": list(dict.fromkeys([*(chat.get("owned_uids") or []), *uids]))})


async def _fetch(live: _Live) -> None:
    """Der er skrevet i appen. Beskeden og svaret hentes fra samtalens fil ind i hubben."""
    try:
        await asyncio.sleep(0.3)
        async with live.fetching:
            live.moved(await asyncio.to_thread(fetch_new, live.chat_id, _transcript(live.config, live.sid), live.offset))
    except Exception as exc:
        print(f"[AI-CLI-Hub] En besked fra Claude-appen kunne ikke hentes: {exc}", flush=True)
    live.rest()


async def _fetch_inserted(live: _Live, turn: Turn | None, path: Path | None, start: int, end: int, uids: set[str]) -> None:
    """Der blev skrevet i appen midt i hubbens eget svar. Kun de beskeder mangler, og svaret er først slut bagefter."""
    try:
        async with live.fetching:
            await asyncio.to_thread(fetch_inserted, live.chat_id, path, start, end, uids)
    except Exception as exc:
        print(f"[AI-CLI-Hub] En besked fra Claude-appen kunne ikke hentes: {exc}", flush=True)
    if turn:
        turn.finish(0)
    live.rest()


def fetch_inserted(chat_id: str, path: Path | None, start: int, end: int, uids: set[str]) -> None:
    from app.chat_manager import CHAT_LOCK, load_chat, save_changes
    from app.history_manager import _parse_messages, _read_from

    if not path:
        return
    lines = [line for line in _read_from(path, start, end)[0] if any(uid in line for uid in uids)]
    with CHAT_LOCK:
        chat = load_chat(chat_id)
        if not chat or chat.get("imported_uid"):  # samtaler fra appen hentes af den almindelige synkronisering
            return
        account = (chat.get("app") or {}).get("account") or FIRST
        fresh = [m for m in _parse_messages(account, lines, {"updated_at": int(time.time())}) if m["role"] == "user"]
        if fresh:
            save_changes(chat_id, {"messages": [*chat["messages"], *fresh], "updated_at": int(time.time())})


def fetch_new(chat_id: str, path: Path | None, offset: int | None) -> int | None:
    """Lægger det nye fra filen ind i samtalen og giver stedet, der er læst til. Det, der skrives imens, hentes næste gang."""
    from app.chat_manager import CHAT_LOCK, load_chat, save_changes
    from app.flow import fold
    from app.history_manager import _parse_messages, _read_from, followed

    if not path or offset is None or _size(path) <= offset:
        return _size(path) or offset
    with CHAT_LOCK:
        chat = load_chat(chat_id)
        if not chat or chat.get("imported_uid"):  # samtaler fra appen hentes af den almindelige synkronisering
            return _size(path)
        lines, end = _read_from(path, offset)
        account = (chat.get("app") or {}).get("account") or FIRST
        fresh = _merge(fold(_parse_messages(account, lines, {"updated_at": int(time.time())})))
        if fresh:
            save_changes(chat_id, {**followed(chat, fresh, path), "messages": [*chat["messages"], *fresh], "updated_at": int(time.time()), "app_offset": end})
        return end


def _merge(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Claude gemmer hvert afsnit for sig. I hubben er ét svar én besked."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if out and m["role"] == "assistant" == out[-1]["role"]:
            changed = [x["changed"] for x in (out[-1], m) if x.get("changed")]
            out[-1] = {**m, "id": out[-1]["id"], "content": "\n\n".join(t for t in (out[-1]["content"], m["content"]) if t), "parts": [*out[-1]["parts"], *_parts(m)],
                       **({"changed": flow.join_changed(*changed)} if changed else {})}
        else:
            out.append({**m, "parts": _parts(m)} if m["role"] == "assistant" else m)
    for m in out:
        m.pop("work", None)
    return out


def _parts(m: dict[str, Any]) -> list[dict[str, Any]]:
    text = [{"t": "text", "text": m["content"]}] if m["content"] else []
    return text + ([{"t": "work", "steps": m["work"]}] if m.get("work") else [])


# --- Det, resten af hubben bruger ---

def _split(cmd: list[str]) -> tuple[list[str], str]:
    """Skiller kommandoen til ét svar ad: Claude med valg, og beskeden."""
    args, text = cmd[:-2], cmd[-1]
    if "--resume" in args:
        i = args.index("--resume")
        args = args[:i] + args[i + 2:]
    return [*args, "--input-format", "stream-json", *spoerg.live_flags(args)], text


async def start_turn(chat: dict[str, Any], account: str, cmd: list[str], cwd: str, env: dict[str, str], sid: str | None, status: Any) -> Turn:
    """Sender beskeden til den Claude, der allerede har samtalen, eller starter en. Kan rejse FileNotFoundError ligesom et program."""
    async with _start_lock(chat["id"]):
        return await _start_turn(chat, account, cmd, cwd, env, sid, status)


def _start_lock(chat_id: str) -> asyncio.Lock:
    return _starting.setdefault(chat_id, asyncio.Lock())


async def _start_turn(chat: dict[str, Any], account: str, cmd: list[str], cwd: str, env: dict[str, str], sid: str | None, status: Any) -> Turn:
    args, text = _split(cmd)
    chat_id, sid = chat["id"], sid or ""
    live = _live.get(chat_id)
    if live and not live.idle.is_set():
        known = live.same(account, live.args, cwd, sid)
        status("Claude er ved at svare på det forrige. Din besked kommer lige efter...")
        await live.idle.wait()
        sid = live.sid if known else sid  # et nyt, hvis samtalen blev ryddet i appen imens
    # Er kun model, indsats eller Ultracode ændret, skiftes det i den, der kører. Blev den startet forfra, ville dens agenter i baggrunden dø.
    if live and live.args != args and "--model" in live.args and "--model" in args and _others(live.args) == _others(args) and live.same(account, live.args, cwd, sid):
        at, end = _chosen(args)
        _switch(live, args[at:end])
    if live and live.at_work() and not live.same(account, args, cwd, sid):  # lukkes den nu, dør agenterne i baggrunden
        more = _adjust(live, account, args, cwd, sid)
        if more is None:
            text += await _let_finish(live, status)
        else:
            args, text = live.args, text + more
    # Hjælpernes model ligger i miljøet og gælder fra næste start. En Claude, der kører, startes ikke forfra for det: så døde det, den har i baggrunden.
    if live and not (live.same(account, args, cwd, sid) and live.proc and live.proc.returncode is None):
        await live.idle.wait()
        await live.close()
        live = None
    if live is None:
        live = _Live(chat_id, account, args, cwd, env, sid)
        path = await asyncio.to_thread(_transcript, live.config, sid)
        other = await asyncio.to_thread(open_elsewhere, live.config, sid)
        while other and other.get("status") == "busy":
            status("Venter på, at svaret i appen er færdigt...")
            await asyncio.sleep(1)
            other = await asyncio.to_thread(open_elsewhere, live.config, sid)
        app = chat.get("app") or {}
        # En samtale fra appen passer appen selv videre, når hubben er færdig med sit svar.
        live.ours = live.keep = bool(app["mine"]) if "mine" in app else not (chat.get("imported_uid") or other or await asyncio.to_thread(_known_to_app, path))
        live.moved(_size(path) or None)
        try:
            await live.start(str(chat.get("title") or ""), str((other or {}).get("bridgeSessionId") or ""))
        except BaseException:
            await live.close()
            raise
        _live[chat_id] = live
    turn = Turn(live, text)
    live.say(turn)
    if not live.ours:
        live.tasks.append(asyncio.create_task(_give_way(live, turn)))
    return turn


def _apart(args: list[str]) -> tuple[list[str], str]:
    """Kommandoen uden det, der kan skiftes undervejs, og hubbens egne oplysninger for sig."""
    rest, about, i = [], "", 0
    while i < len(args):
        if args[i] in ("--model", "--effort", "--settings", "--append-system-prompt"):
            about = args[i + 1] if args[i] == "--append-system-prompt" else about
            i += 2
        else:
            rest.append(args[i])
            i += 1
    return rest, about


def _adjust(live: _Live, account: str, args: list[str], cwd: str, sid: str) -> str | None:
    """Skifter valgene i den Claude, der har agenter i gang. Giver det, der skal med i beskeden, eller None, når det ikke kan lade sig gøre."""
    (rest, about), (old_rest, old_about) = _apart(args), _apart(live.args)
    if live.closing or (live.account, live.cwd, live.sid, old_rest) != (account, cwd, sid, rest):
        return None
    at, end = _chosen(args)
    _switch(live, args[at:end])
    if [a for a in live.args if a != old_about] != [a for a in args if a != about]:
        return None
    if about == old_about:
        return ""
    from app import plain_text

    live.args = args
    return plain_text.note(about)


async def _let_finish(live: _Live, status: Any) -> str:
    """Det nye valg kræver en ny Claude, men den gamle har stadig agenter i gang. Stop her stopper dem. Giver det, der skal med i beskeden."""
    from app import plain_text
    from app.chat_manager import get_active_run

    begun = time.time()
    try:
        while live.at_work() or not live.idle.is_set():
            if live.background and live.only_commands() and live.idle.is_set():
                if time.time() - begun > COMMAND_WAIT_S:
                    live.stop_background()
                    return plain_text.note("Kommandoer, du havde i gang i baggrunden, blev stoppet, fordi brugeren valgte en anden indstilling. Start dem igen, hvis der stadig er brug for dem.")
                status("En kommando i baggrunden bliver færdig først. Tryk på stop for at stoppe den...")
            else:
                status("Agenterne i baggrunden bliver færdige først. Tryk på stop for at stoppe dem...")
            await asyncio.sleep(0.5)
        return ""
    except asyncio.CancelledError:
        if not (get_active_run(live.chat_id) or {}).get("closing"):
            live.stop_background()
        raise


async def _give_way(live: _Live, turn: Turn) -> None:
    """Skrives der i Claude-appen midt i hubbens svar, starter appen sin egen Claude på samtalen. Så stopper hubbens, for ellers
    arbejder to på det samme uden at vide det. Den i appen har alt det, der er lavet, og hubben følger den."""
    while turn.returncode is None:
        await asyncio.sleep(1)
        other = await asyncio.to_thread(open_elsewhere, live.config, live.sid)
        if other and other.get("status") == "busy" and turn.returncode is None:
            turn.in_app = True
            turn.finish(0)
            live.interrupt(turn)
            if live.background:  # de har deres eget arbejde og skal have lov at blive færdige. Så lukkes den
                return
            await live.close(force=True)
            return


# Hvor mange agenter Claude selv må sætte i gang: under 5, 10 og 50, og så mange der er brug for.
SIZES = ("small", "medium", "large", "unrestricted")
_OLD_ULTRACODE = '{"ultracode":true}'  # før man kunne vælge, hvor mange agenter


def size_of(ultracode: Any) -> str:
    """Tom er slået fra. Det gamle ja er "mange". Et ukendt ord må aldrig nå Claude, for så falder alle valgene bort."""
    return "" if not ultracode or ultracode == "off" else ultracode if ultracode in SIZES else "large"


def _settings(size: str) -> dict[str, Any]:
    return {"ultracode": bool(size), "workflowSizeGuideline": size or None}


def choice(model: str, effort: str, ultracode: str) -> list[str]:
    """Model, indsats og Ultracode, som Claude startes med. De tre er uafhængige af hinanden."""
    flags = ["--settings", json.dumps(_settings(ultracode), separators=(",", ":"))] if ultracode else []
    return [*(["--model", model] if model else []), *(["--effort", effort] if effort else []), *flags]


def _chosen(args: list[str]) -> tuple[int, int]:
    """Hvor valgene står i det, Claude blev startet med."""
    at = end = args.index("--model") if "--model" in args else len(args)
    while end < len(args) and args[end] in ("--model", "--effort", "--settings"):
        end += 2
    return at, end


def _others(args: list[str]) -> list[str]:
    at, end = _chosen(args)
    return [*args[:at], *args[end:]]


def set_choice(chat_id: str, account: str, model: str, effort: str, ultracode: str) -> None:
    """Skifter model, indsats og Ultracode i den Claude, der allerede har samtalen, så Claude-appen viser det samme med det samme."""
    live = _live.get(chat_id)
    if live and live.account == account and model:
        _switch(live, choice(model, effort, ultracode))


def restore(chat_id: str, chosen: list[str], after_work: bool = False) -> None:
    """Valget, der gælder igen, når det svar, der lige er sat i gang, er færdigt. after_work: først når også det, svaret satte i gang i baggrunden, er det."""
    live = _live.get(chat_id)
    if live and not live.idle.is_set():
        live.later, live.after_work = chosen, after_work


def _plain(chosen: list[str]) -> list[str]:
    """Model og indsats uden Ultracode."""
    return chosen[:chosen.index("--settings")] if "--settings" in chosen else chosen


def _switch(live: _Live, new: list[str]) -> None:
    at, end = _chosen(live.args)
    old = live.args[at:end]
    asked, live.later, live.after_work = live.later or old, [], False
    if not old or not new or old == new:
        return
    if not live.idle.is_set() and _plain(old) != _plain(new):
        # Et svar, der er i gang, laves færdigt med samme model og indsats. Resten skiftes, når det er færdigt.
        live.later = new
        if asked[1] != new[1]:
            return  # en ny model har sit eget valg af Ultracode
        new = [*_plain(old), *new[len(_plain(new)):]]
        if old == new:
            return
    if old[1] != new[1]:
        live.ask("valg", {"subtype": "set_model", "model": new[1]})
    if old[2:] != new[2:]:
        # Samlet, for Claude slår selv Ultracode fra, når indsatsen ændres alene.
        now = dict(zip(new[::2], new[1::2]))
        live.ask("valg", {"subtype": "apply_flag_settings", "settings": {"effortLevel": now.get("--effort"), **_settings(""), **json.loads(now.get("--settings", "{}"))}})
    live.args = [*live.args[:at], *new, *live.args[end:]]
    chat_id = live.chat_id
    from app.chat_manager import CHAT_LOCK, load_chat, save_changes

    with CHAT_LOCK:  # så den også starter med de rigtige valg efter en genstart af hubben
        app = (load_chat(chat_id) or {}).get("app")
        if app:
            save_changes(chat_id, {"app": {**app, "args": live.args}})


async def stop_current(chat_id: str) -> None:
    """Stopper det, hubbens egen Claude selv er gået i gang med, eller som er skrevet til den i appen."""
    live = _live.get(chat_id)
    if not live or live.turn is not None or (live.idle.is_set() and not spoerg.waiting(chat_id)):
        return
    if live.idle.is_set():  # kun en hjælper venter på svar
        for task in filter(None, (h["task"] for h in live.helpers.list())):
            live.ask("hjaelper", {"subtype": "stop_task", "task_id": task})
    live._send({"type": "control_request", "request_id": f"stop-{uuid.uuid4().hex}", "request": {"subtype": "interrupt"}})
    spoerg.drop(live)
    try:
        await asyncio.wait_for(live.idle.wait(), live.patience(8))
    except asyncio.TimeoutError:
        await live.close(force=True)


async def drop_guest(chat_id: str, guest: str) -> None:
    """Gæsten er gået. Det, den satte i gang i baggrunden, stopper, men ejerens eget arbejde i samme samtale fortsætter."""
    live = _live.get(chat_id)
    if not live or not (live.of(guest) or live.guest == guest):
        return
    live.stop_background(guest)
    for _ in range(20):  # Claude rydder selv op efter sine kommandoer, når den får lov
        if not live.of(guest) and (live.idle.is_set() or live.turn):
            break
        await asyncio.sleep(0.1)
    if live.turn is None and live.guest == guest and (live.at_work() or not live.idle.is_set()):
        if live._tasks() - live.of(guest):
            await stop_current(chat_id)
        else:
            await live.close(force=True)  # ellers gik den selv videre med det, den nåede. Den åbnes igen i appen bagefter


async def forget(chat_id: str) -> None:
    """Samtalen er slettet i hubben."""
    live = _live.get(chat_id)
    if live:
        live.how = None
        await live.close(force=not live.idle.is_set())


async def leave(account: str) -> bool:
    """Kontoen skal fjernes. Lukker de samtaler, der bare står åbne, og siger, om en af dem stadig arbejder."""
    mine = [live for live in list(_live.values()) if live.account == account]
    if any(live.at_work() for live in mine):
        return True
    for live in mine:
        live.how = None
        await live.close(force=False)
    return False


async def close_idle() -> None:
    """Lukker dem, der ikke er midt i et svar. Resten lukker selv, når de er færdige."""
    for live in list(_live.values()):
        live.keep = False
    for live in list(_live.values()):
        if live.idle.is_set():
            live.rest()


async def close_spare() -> None:
    """Hukommelsen er ved at slippe op: luk dem, der kun står åbne for at være hurtige. De startes igen, når der bliver skrevet."""
    for live in list(_live.values()):
        if live.keep and live.turn is None and live.idle.is_set() and not live.at_work() and time.time() - live.used > 60 and not _start_lock(live.chat_id).locked():
            await live.close()


async def stop() -> None:
    if _loop_task:
        _loop_task.cancel()
    await asyncio.gather(*(live.close() for live in list(_live.values())), return_exceptions=True)


def _recent() -> list[dict[str, Any]]:
    from app.chat_manager import is_running, list_open_in_app

    now = time.time()
    chats = [c for c in list_open_in_app() if now - float(c.get("updated_at") or 0) < KEEP_S]
    chats.sort(key=lambda c: float(c.get("updated_at") or 0), reverse=True)
    return [c for c in chats[:MAX_OPEN] if not is_running(c["id"])]


async def _tend() -> None:
    """Holder de nyeste samtaler åbne i appen, også efter en genstart eller et skift af version."""
    recent = await asyncio.to_thread(_recent)
    ids = {c["id"] for c in recent}
    for cid, live in list(_live.items()):
        if cid not in ids and live.idle.is_set() and not live.at_work() and time.time() - live.used > 60 and not (lock := _start_lock(cid)).locked():
            async with lock:  # så en ny besked venter, til den er helt lukket
                await live.close()
    for meta in recent:
        cid = meta["id"]
        if cid in _live or time.time() - _fails.get(cid, 0) < 900 or not handover.is_active() or not ram_guard.room_for(0.35):
            continue
        lock = _start_lock(cid)
        if not lock.locked():  # ellers er et svar ved at starte den
            async with lock:
                await _open(cid)


async def _open(cid: str) -> None:
    """Åbner samtalen i Claude, så den også kan bruges i appen."""
    from app.chat_manager import _claude_env, _find_bin, load_chat
    from app import styring

    chat = await asyncio.to_thread(load_chat, cid)
    app = (chat or {}).get("app") or {}
    key = "chat_sessions" if (chat or {}).get("last_surface") == "chat" else "provider_sessions"
    sid = ((chat or {}).get(key) or {}).get(app.get("account"))
    if not sid or accounts.gone(app["account"]) or accounts.is_paused(app["account"]) or not app.get("args") or not Path(app.get("cwd") or "/-").is_dir():
        return
    env = _claude_env(app["account"], {**os.environ, "AI_HUB_CHAT": cid, styring.PROOF: styring.proof_for(cid), "TERM": "xterm-256color"})
    said = dict(zip(app["args"], app["args"][1:]))
    spar.env(env, said.get("--model", ""), str(chat.get("effort") or ""))
    live = _Live(cid, app["account"], [*app["args"], *spoerg.live_flags(app["args"])], app["cwd"], env, sid)
    path = await asyncio.to_thread(_transcript, live.config, sid)
    if not path or await asyncio.to_thread(open_elsewhere, live.config, sid):
        return
    live.offset = (chat or {}).get("app_offset")
    if live.offset == 0 and (chat or {}).get("app_new") != sid:  # 0 betyder kun "hent det hele" efter /clear
        live.offset = None
    live.moved(await asyncio.to_thread(fetch_new, cid, path, live.offset))
    if cid in _live or cid not in {c["id"] for c in await asyncio.to_thread(_recent)} or accounts.gone(app["account"]) or accounts.is_paused(app["account"]):
        return  # der er lige skrevet i den, eller kontoen er lige fjernet
    many = choice("", "", "large")[1]
    live.args = [_find_bin("claude"), *(many if a == _OLD_ULTRACODE else a for a in live.args[1:])]
    _live[cid] = live
    try:
        await live.start(str(chat.get("title") or ""))
    except OSError:
        _live.pop(cid, None)
        _fails[cid] = time.time()
        await live.close()
    except BaseException:
        _live.pop(cid, None)
        await live.close()
        raise


async def _loop() -> None:
    await asyncio.sleep(4)
    while True:
        try:
            for live in list(_live.values()):
                live.doze()
                live.remember()
            if enabled() and handover.is_active():
                await _tend()
        except Exception as exc:
            print(f"[AI-CLI-Hub] Samtaler i Claude-appen: {exc}", flush=True)
        await asyncio.sleep(30)


def start() -> None:
    global _loop_task
    _loop_task = asyncio.create_task(_loop())


def live_of(chat_id: str) -> _Live | None:
    return _live.get(chat_id)


def is_open(chat_id: str) -> bool:
    live = _live.get(chat_id)
    return bool(live and live.proc and live.proc.returncode is None and not live.closing)


def busy() -> bool:
    return any(not live.idle.is_set() or live.at_work() for live in _live.values())


def slip(chat_id: str, item: dict[str, Any], text: str) -> bool:
    """Giver Claude beskeden, mens den arbejder. Falsk, når der ikke er et svar i gang, den kan komme med i."""
    live = _live.get(chat_id)
    if not live or not live.turn or live.closing or live.turn.in_app or live.turn.returncode is not None or not live.proc or live.proc.returncode is not None:
        return False
    if live.current != live.turn.id and live.current not in live.mine:
        return False
    if not has(chat_id, item["id"]):
        live.slip(item, text)
    return True


def has(chat_id: str, message_id: str) -> bool:
    """Har Claude allerede fået beskeden?"""
    live = _live.get(chat_id)
    return bool(live) and (message_id in live.read or any(x["id"] == message_id for x in live.sent.values()))


def unread(chat_id: str, message_ids: list[str]) -> None:
    """Claude læste dem, men nåede ikke at gøre noget ved dem. De skal gives igen senere."""
    if live := _live.get(chat_id):
        live.read.difference_update(message_ids)


def recall(chat_id: str, message_id: str) -> None:
    if live := _live.get(chat_id):
        live.recall(message_id)


def at_work() -> list[str]:
    """Samtaler, hvor Claude arbejder videre efter svaret."""
    return [cid for cid, live in list(_live.items()) if live.turn is None and live.at_work()]


def background() -> dict[str, list[dict[str, Any]]]:
    """Det, der arbejder videre i baggrunden, for hver samtale."""
    return {cid: list(live.background) for cid, live in _live.items() if live.background and live.at_work()}


def overview() -> dict[str, Any]:
    return {"claude": enabled(), "open": sum(1 for live in _live.values() if live.keep)}
