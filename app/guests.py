"""Gæsteadgang: en anden beder om lov til at bruge denne hub i nogle timer.

Alt er lukket for en gæst, medmindre det står på listen herunder. Gæsten har sin egen cookie, som
resten af hubbens login ikke kender, så glemmer en ny side at spørge her, er der lukket.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from app.auth import SESSION_COOKIE, _check_tailscale_sso, _check_trusted_proxy, client_ip, get_current_user, is_https, validate_token
from app.chat_manager import _ACTIVE_RUNS, IMAGE_EXT_RE, UPLOADS_DIR, asked_by, cancel_and_wait, get_upload_path, load_chat, save_changes
from app import changes, claude_live, filer, gaesterum, handover, push, resume, security_log, side, sprog, static_cache, waiting

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
STATE_FILE = DATA_DIR / "guests.json"
COOKIE = "ai_hub_gaest"
SCOPE_KEY = "aihub_guest"
HOURS = (1, 4, 8, 24, 72)
PERMANENT = -1  # indtil ejeren smider gæsten ud
FOREVER = 4102444800  # år 2100
MAX_SAVED = 20
LEVELS = ("own", "one", "room", "help")  # "one" og "room" gemmes som "own" med samtalen i "chat" eller projektet i "room", så en ældre udgave ikke giver mere lov, end den skal
MOST_MESSAGES = 10_000
MAX_PENDING = 3
PENDING_S = 3600  # en forespørgsel, ingen svarer på, forsvinder
MAX_CHATS = 50
MAX_UPLOADS = 200 * 1024 * 1024
BODY_S = 30  # så længe må en besked være om at nå frem

_lock = threading.RLock()
_cache: tuple[tuple[int, int], dict[str, Any]] | None = None
_asked: list[tuple[float, str]] = []
_pending_chats: dict[str, int] = {}
_pending_uploads: dict[str, int] = {}
_tasks: set[asyncio.Task] = set()


def _read() -> dict[str, Any]:
    global _cache
    try:
        st = STATE_FILE.stat()
    except OSError:
        return {"open": False, "guests": []}
    key = (st.st_mtime_ns, st.st_size)
    if not _cache or _cache[0] != key:
        try:
            _cache = (key, filer.read(STATE_FILE, {}))
        except filer.FilFejl:
            return {"open": False, "guests": []}
    return json.loads(json.dumps(_cache[1]))


@contextmanager
def _state() -> Iterator[dict[str, Any]]:
    with _lock, filer.edit(STATE_FILE, {"open": False, "guests": []}) as data:  # filens lås gælder også den anden udgave under en opdatering
        yield data
        now = time.time()
        kept = [g for g in data["guests"] if not (g["status"] == "pending" and now - g["created"] > PENDING_S)]
        old = {g["id"] for g in kept[:-30] if g["status"] != "active"}  # en gæst med adgang må aldrig falde ud af listen
        data["guests"] = [g for g in kept if g["id"] not in old]


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _by_key(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    digest = _hash(key)
    return next((g for g in _read()["guests"] if secrets.compare_digest(g["hash"], digest)), None)


def _live(g: dict[str, Any] | None) -> bool:
    return bool(g) and g["status"] == "active" and g["expires"] > time.time()


def still_in(gid: str) -> bool:
    return _live(next((g for g in _read()["guests"] if g["id"] == gid), None))


def known(gid: str) -> dict[str, Any]:
    """Gæsten med det nummer. Er den gledet ud af listen, må den ikke mere end den mindste adgang."""
    return next((g for g in _read()["guests"] if g["id"] == gid), {"id": gid, "level": "own", "chats": []})


def _find(data: dict[str, Any], gid: str) -> dict[str, Any]:
    g = next((g for g in data["guests"] if g["id"] == gid), None)
    if not g:
        raise HTTPException(status_code=404, detail="Gæsten findes ikke længere")
    return g


def _hours(n: int) -> str:
    return "permanent" if n == PERMANENT else "1 time" if n == 1 else f"{n} timer"


def _note(g: dict[str, Any], text: str) -> None:
    g["log"] = [*g.get("log", []), [int(time.time()), text]][-100:]


def has_been_in(chat_id: str) -> bool:
    """Har en gæst startet samtalen eller skrevet i den? Også en gæst, der er gået igen, for teksten står der stadig."""
    if any(chat_id in g.get("chats", []) or chat_id in g.get("sent", []) for g in _read()["guests"]):
        return True
    # Listen over gæster glemmer de ældste. Det gør samtalen ikke.
    try:
        chat = load_chat(chat_id) or {}
    except ValueError:
        return False
    return bool(chat.get("guest")) or any(m.get("guest") for m in chat.get("messages") or [])


def current(request: Request) -> dict[str, Any] | None:
    """Gæsten bag kaldet, når det kommer fra en gæst. Sat af filteret, aldrig ud fra noget i selve kaldet."""
    return request.scope.get(SCOPE_KEY)


def sender(request: Request) -> str:
    """Gæsten, der har skrevet beskeden. Tom, når det er ejeren."""
    return (current(request) or {}).get("id", "")


def may_see(request: Request, chats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    g = current(request)
    if not g or g["level"] == "help":
        return chats
    return [c for c in chats if c["id"] in g["chats"]]


def created(request: Request, chat_id: str) -> None:
    g = current(request)
    if not g:
        return
    save_changes(chat_id, {"guest": g["id"], "guest_level": g["level"]})  # så den kan kendes og holdes i snor
    with _state() as data:
        mine = _find(data, g["id"])
        mine["chats"] = [*mine["chats"], chat_id]
        _note(mine, f"Startede en samtale ({chat_id})")


# --- Filteret ---

_CHAT = r"/api/chats/(?P<chat>[0-9a-f]{4,32})"
_ALWAYS = [
    ("GET", r"/|/sw\.js|/static/[^\\]*|/gaest|/favicon\.ico|/static-ext/mermaid\.js|/apple-touch-icon[\w-]*\.png|/api/health|/api/auth/me"),
    ("GET|POST", r"/api/gaest/(ping|request|status|extend|leave)"),
    ("GET", r"/api/(chats|chat/models|search)"),
    ("POST", r"/api/chats|/api/voice/(transcribe|ready)"),
    ("GET", _CHAT + r"(/stream|/queue|/ask|/files/[\w.-]+)?"),
    ("POST", _CHAT + r"/(message|queue|queue/[\w-]+/now|cancel|upload|ask)"),
    ("PATCH", _CHAT),
    ("DELETE", _CHAT + r"/queue/[\w-]+"),
]
_HELP = [
    ("GET", r"/api/(chat-projects|history)"),
    ("POST", r"/api/history/import"),
]
# Siden spørger om disse ved start. En gæst får tomme svar frem for fejl.
_EMPTY: dict[str, dict[str, Any]] = {
    "/api/chat-projects": {"projects": []}, "/api/skills": {"skills": []}, "/api/styring": {"active": [], "devices": []},
    "/api/projects": {"projects": []}, "/api/sessions": {"sessions": []}, "/api/rc": {"services": []},
}


def _screen(name: str) -> bool:
    """Et billede af ejerens egen skærm eller browser. De ældre fra browseren hedder bare browser.jpg."""
    return "styring-" in name or name.endswith("_browser.jpg")


def _allowed(method: str, path: str, g: dict[str, Any]) -> bool:
    if "/files/" in path and _screen(path):
        return False
    if g.get("chat") and not _one_may(method, path, g):
        return False
    for methods, pattern in _ALWAYS + (_HELP if g["level"] == "help" else []):
        if method not in methods.split("|"):
            continue
        m = re.fullmatch(pattern, path)
        if not m:
            continue
        chat = m.groupdict().get("chat")
        return not chat or g["level"] == "help" or chat in g["chats"]
    return False


def _one_may(method: str, path: str, g: dict[str, Any]) -> bool:
    """Gæsten er lukket ind i én af ejerens samtaler: skrive og stoppe sit eget, men ikke starte nye samtaler, svare agenten for ejeren eller stoppe ejerens arbejde."""
    m = re.fullmatch(_CHAT + r"/(?P<what>cancel|ask|queue/(?P<mid>[\w-]+)(/now)?)", path)
    if method not in ("POST", "DELETE") or not m:
        return path != "/api/chats" or method != "POST"
    if m["what"] == "ask":
        return False
    cid = m["chat"]
    if m["mid"] and not any(q["id"] == m["mid"] and q.get("guest") == g["id"] for q in (load_chat(cid) or {}).get("queue") or []):
        return False
    if method == "DELETE":
        return True
    there = handover.runs_elsewhere().get(cid)
    busy = cid in _ACTIVE_RUNS or there or cid in claude_live.at_work()
    return not busy or g["id"] in (asked_by(cid), (there or {}).get("guest"))


def _tame(path: str, method: str, body: bytes, only: bool = False) -> bytes:
    """Gæster uden »hjælp« får almindelig chat: ingen filer på serveren, ingen kommandoer."""
    try:
        data = json.loads(body or b"{}")
        assert isinstance(data, dict)
    except (ValueError, AssertionError):
        return b"{}"
    if method == "PATCH" and only:
        return b"{}"  # ejerens samtale beholder navn og model. Gæstens eget valg følger med beskeden
    if method == "PATCH":
        data = {k: v for k, v in data.items() if k in ("title", "provider", "model", "effort", "pinned")}
        return json.dumps({**data, "surface": "chat"}).encode()
    keep = ("title", "prompt", "provider", "model", "effort", "attachments", "spoken")
    mid = data.get("message_id") or ""
    data = {k: v for k, v in data.items() if k in keep}
    if re.fullmatch(r"[\w-]{1,64}", str(mid)):  # så en besked, der sendes igen, ikke bliver læst to gange
        data["message_id"] = str(mid)
    chat = re.match(_CHAT, path)
    if "attachments" in data:  # alt bygges forfra ud fra den gemte fil, så gæsten ikke selv bestemmer adresser og navne
        found = []
        for item in data["attachments"] or []:
            if not chat or not isinstance(item, dict):
                continue
            name = Path(str(item.get("path") or "")).name
            if _screen(name):
                continue
            try:
                file = get_upload_path(chat["chat"], name)
            except (ValueError, OSError):
                continue
            short = name.split("_", 2)[-1]
            found.append({"name": short, "saved_name": name, "path": str(file), "url": f"/api/chats/{chat['chat']}/files/{name}",
                          "is_image": bool(IMAGE_EXT_RE.search(short)), "size": file.stat().st_size})
        data["attachments"] = found
    return json.dumps({**data, "surface": "chat"}).encode()


def _count(g: dict[str, Any], chat_id: str, body: bytes) -> bool:
    """Skriver beskeden i gæstens log. Falsk, når gæsten ikke må sende flere. En besked, der sendes igen med samme nummer, tæller kun én gang."""
    try:
        mid = str(json.loads(body).get("message_id") or "")[:80]
        mid = mid and f"{chat_id}:{mid}"  # det samme nummer i en anden samtale er en ny besked
    except (ValueError, AttributeError):
        mid = ""
    with _state() as data:
        mine = _find(data, g["id"])
        if not mid or mid not in mine.get("mids", []):
            if mine.get("max") and mine.get("used", 0) >= mine["max"]:
                return False
            mine.update(used=mine.get("used", 0) + 1, mids=[*mine.get("mids", []), *([mid] if mid else [])][-20:])
        mine["sent"] = sorted({*mine.get("sent", []), chat_id})
        _note(mine, f"Skrev i en samtale ({chat_id})")
    return True


def _too_much(g: dict[str, Any], method: str, path: str, request: Request) -> str:
    msg, ticket = _reserve_quota(g, method, path, request)
    if ticket is not None:
        _release_quota(ticket)
    return msg


def _reserve_quota(g: dict[str, Any], method: str, path: str, request: Request) -> tuple[str, dict[str, Any] | None]:
    if method != "POST":
        return "", None
    gid = g["id"]
    with _lock:
        fresh = next((row for row in _read()["guests"] if row["id"] == gid), g)
        chats = fresh.get("chats") or []
        if path == "/api/chats":
            if len(chats) + _pending_chats.get(gid, 0) >= MAX_CHATS:
                return "Du kan ikke starte flere samtaler som gæst", None
            _pending_chats[gid] = _pending_chats.get(gid, 0) + 1
            return "", {"kind": "chat", "gid": gid}
        if path.endswith("/upload"):
            size = request.headers.get("content-length", "")
            used = sum(f.stat().st_size for c in chats for f in (UPLOADS_DIR / c).glob("*") if f.is_file())
            if not size.isdigit() or used + _pending_uploads.get(gid, 0) + int(size) > MAX_UPLOADS:
                return "Der er ikke plads til flere filer som gæst", None
            amount = int(size)
            _pending_uploads[gid] = _pending_uploads.get(gid, 0) + amount
            return "", {"kind": "upload", "gid": gid, "bytes": amount}
    return "", None


def _release_quota(ticket: dict[str, Any] | None) -> None:
    if not ticket:
        return
    gid = ticket["gid"]
    with _lock:
        if ticket["kind"] == "chat":
            left = _pending_chats.get(gid, 0) - 1
            if left > 0:
                _pending_chats[gid] = left
            else:
                _pending_chats.pop(gid, None)
        elif ticket["kind"] == "upload":
            left = _pending_uploads.get(gid, 0) - int(ticket["bytes"])
            if left > 0:
                _pending_uploads[gid] = left
            else:
                _pending_uploads.pop(gid, None)


def _owner(request: Request) -> bool:
    """Er det ejeren selv, gælder gæstecookien ikke."""
    return bool(_check_tailscale_sso(request) or _check_trusted_proxy(request.headers) or validate_token(request.cookies.get(SESSION_COOKIE)))


class GuestGate:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        request = Request({**scope, "type": "http"})
        key = request.cookies.get(COOKIE)
        g = _by_key(key) if key else None
        if not g or g["status"] == "pending" or await asyncio.to_thread(_owner, request):
            return await self.app(scope, receive, send)
        g = _by_key(key)  # der blev ventet, og imens kan ejeren have smidt gæsten ud eller ændret adgangen
        if not _live(g):  # udløbet eller smidt ud: kun siderne til at bede om adgang igen
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 4403})
        method, path = scope["method"], scope["path"]
        method = "GET" if method == "HEAD" else method
        if not _allowed(method, path, g):
            empty = _EMPTY.get(path) if method == "GET" else None
            answer = JSONResponse(empty) if empty is not None else JSONResponse({"detail": "Det har du ikke adgang til som gæst"}, status_code=403)
            return await answer(scope, receive, send)

        full, quota_ticket = _reserve_quota(g, method, path, request)
        if full:
            return await JSONResponse({"detail": full}, status_code=413)(scope, receive, send)
        try:
            scope = {**scope, SCOPE_KEY: g}
            if method in ("POST", "PATCH") and re.fullmatch(r"/api/chats(/[0-9a-f]+(/(message|queue))?)?|/api/history/import", path):
                upstream = receive

                async def whole() -> bytes | None:
                    body = b""
                    while True:
                        part = await upstream()
                        if part["type"] != "http.request":
                            return None
                        body += part.get("body", b"")
                        if len(body) > 2_000_000 or not part.get("more_body", False):
                            return body

                try:
                    body = await asyncio.wait_for(whole(), BODY_S)
                except asyncio.TimeoutError:
                    return await JSONResponse({"detail": "Beskeden var for længe undervejs. Prøv igen"}, status_code=408, headers={"Connection": "close"})(scope, receive, send)
                if body is None:
                    return
                if len(body) > 2_000_000:
                    return await JSONResponse({"detail": "Beskeden er for lang"}, status_code=413)(scope, receive, send)
                # Adgangen kan være slut, mens beskeden var undervejs.
                now = _by_key(key)
                if not _live(now) or now["level"] != g["level"]:
                    return await JSONResponse({"detail": "Gæsteadgangen er slut"}, status_code=401)(scope, receive, send)
                if g["level"] != "help":
                    body = _tame(path, method, body, bool(g.get("chat")))
                    scope["headers"] = [(k, v) for k, v in scope["headers"] if k not in (b"content-length", b"content-type", b"transfer-encoding")]
                    scope["headers"] += [(b"content-length", str(len(body)).encode()), (b"content-type", b"application/json")]
                sent = False

                async def replay() -> dict[str, Any]:
                    nonlocal sent
                    if sent:
                        return await upstream()
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}

                receive = replay
                if path.endswith(("/message", "/queue")) and not _count(g, path.split("/")[3], body):
                    return await JSONResponse({"detail": "Du har sendt de beskeder, du måtte. Spørg ejeren, om du må sende flere"}, status_code=429)(scope, receive, send)

            if method == "POST" and (chat := re.match(_CHAT, path)) and path.endswith(("/message", "/queue", "/ask")):  # også et svar på agentens spørgsmål
                from app import styring

                with _state() as data:
                    mine = _find(data, g["id"])
                    mine["sent"] = sorted({*mine.get("sent", []), chat["chat"]})
                await styring.guest_came(chat["chat"])

            looked = time.time()

            async def guarded(message: dict[str, Any]) -> None:
                nonlocal looked
                if message["type"] == "http.response.body":
                    if time.time() - looked > 1:
                        looked = time.time()
                        if not _live(_by_key(key)):
                            raise ConnectionError("Gæsteadgangen er slut")
                    if time.time() > g["expires"] and not _live(_by_key(key)):
                        raise ConnectionError("Gæsteadgangen er udløbet")
                await send(message)

            # Svarer den forrige udgave af hubben stadig i samtalen, skal kaldet videre til den. Først her, hvor det er tjekket og skåret til.
            await handover.Relay(self.app)(scope, receive, guarded)
        finally:
            _release_quota(quota_ticket)


# --- Slut ---

async def _stop_runs(gid: str) -> None:
    """Svar og arbejde i baggrunden, som gæsten satte i gang hos denne udgave af hubben."""
    for chat_id in {*_ACTIVE_RUNS, *claude_live._live}:
        try:
            if _ACTIVE_RUNS.get(chat_id, {}).get("guest") == gid:
                await cancel_and_wait(chat_id)
            await claude_live.drop_guest(chat_id, gid)
        except Exception as exc:  # én samtale må ikke holde de andre i gang
            print(f"[AI-CLI-Hub] Kunne ikke stoppe gæstens arbejde: {exc}", flush=True)


async def _stop_work(g: dict[str, Any]) -> None:
    """Kun gæstens eget. Det, ejeren har skrevet i de samme samtaler, bliver og kører videre."""
    gid = g["id"]
    for chat_id in g.get("sent", []):
        try:
            chat = load_chat(chat_id) or {}
            for item in chat.get("queue") or []:
                if item.get("guest", chat.get("guest")) == gid:  # uden: fra før beskederne huskede det
                    await waiting.remove(chat_id, item["id"])
            if (again := chat.get("resume")) and again.get("guest", chat.get("guest")) == gid:
                resume.drop(chat_id)
        except Exception as exc:
            print(f"[AI-CLI-Hub] Kunne ikke rydde op i gæstens samtale: {exc}", flush=True)
    await _stop_runs(gid)
    for chat_id in g.get("chats", []):
        if (load_chat(chat_id) or {}).get("guest") == gid and chat_id not in _ACTIVE_RUNS:
            await asyncio.to_thread(side.end_left, chat_id)


def room_ready(gid: str, files: list[str]) -> str:
    """Navnet på projektet i gæstens lukkede rum, når det er klar til at arbejde i. Tom, når gæsten ikke har et."""
    room = known(gid).get("room")
    if not room or not still_in(gid):
        return ""
    if not gaesterum.folder(gid).exists():  # containeren er lavet forfra, siden gæsten kom ind
        gaesterum.make(gid, room["path"])
    gaesterum.bring(gid, files)
    return room["name"]


async def _close_room(gid: str) -> None:
    try:
        await asyncio.to_thread(gaesterum.end, gid)
    except Exception as exc:  # sweep prøver igen
        print(f"[AI-CLI-Hub] Gæstens rum kunne ikke lukkes: {exc}", flush=True)


async def end(gid: str, why: str, status: str = "ended", *, actor: str = "") -> None:
    with _state() as data:
        g = _find(data, gid)
        if g["status"] not in ("active", "pending"):
            return
        g.update(status=status, extend=None)
        _note(g, why)
        guest_name = g.get("name", "")
    security_log.record(f"guest_{status}", actor=actor, ok=True, detail={"guest_id": gid, "name": guest_name, "reason": why})
    await _stop_work(g)
    await _close_room(gid)


async def sweep() -> None:
    while True:
        await asyncio.sleep(10)
        try:
            for g in _read()["guests"]:
                if g["status"] == "active" and g["expires"] <= time.time():
                    await end(g["id"], "Tiden gik ud")
            for gid in await asyncio.to_thread(gaesterum.left_behind):
                if not still_in(gid) and known(gid).get("status") != "pending":  # der bliver lavet et rum, lige før der siges ja
                    await _close_room(gid)
            # Under et skift kender hver udgave af hubben kun sit eget arbejde, så her stoppes det, den anden sluttede.
            for gid in {r.get("guest") for r in _ACTIVE_RUNS.values()} | {w for live in claude_live._live.values() for w in (live.guest, *live.whose.values())}:
                if gid and not still_in(gid):
                    await _stop_runs(gid)
        except Exception as exc:
            print(f"[AI-CLI-Hub] Oprydning efter gæster fejlede: {exc}", flush=True)


# --- Gæstens side ---

router = APIRouter()


def _public(g: dict[str, Any]) -> dict[str, Any]:
    return {k: g.get(k) for k in ("id", "name", "code", "status", "level", "expires", "extend", "created", "chat", "max", "used")} | {"room": (g.get("room") or {}).get("name", "")}


def _guest(request: Request) -> dict[str, Any]:
    g = _by_key(request.cookies.get(COOKIE) or request.headers.get("x-gaest-key"))
    if not g:
        raise HTTPException(status_code=401, detail="Ingen forespørgsel")
    return g


@router.get("/gaest", include_in_schema=False)
def page():
    static_dir = Path(__file__).parent / "static"
    content = static_cache.stamp_static(sprog.page((static_dir / "gaest.html").read_text(encoding="utf-8")), static_dir)
    return HTMLResponse(content, headers={"Cache-Control": "no-store"})


@router.get("/api/gaest/ping")
def ping(response: Response):
    """Må læses fra en anden hub, så den kan sige, hvorfor man ikke kan komme ind. Røber kun, om der tages imod."""
    response.headers["Access-Control-Allow-Origin"] = "*"
    return {"hub": True, "open": bool(_read()["open"])}


@router.post("/api/gaest/request")
async def request_access(body: dict[str, Any], request: Request):
    name = re.sub(r"[^\w .-]", "", str(body.get("name") or "")).strip()[:30]
    if not name:
        raise HTTPException(status_code=400, detail="Skriv dit navn")
    now = time.time()
    who = await asyncio.to_thread(client_ip, request)
    with _state() as data:
        if not data["open"]:
            security_log.record("guest_request", actor=name, ip=who, ok=False, detail={"reason": "closed"}, every=60)
            raise HTTPException(status_code=403, detail="Denne hub tager ikke imod gæster lige nu")
        _asked[:] = [(t, ip) for t, ip in _asked if now - t < 3600]
        if len(_asked) >= 15 or sum(ip == who for _t, ip in _asked) >= 5 or sum(g["status"] == "pending" and now - g["created"] <= PENDING_S for g in data["guests"]) >= MAX_PENDING:
            security_log.record("guest_request", actor=name, ip=who, ok=False, detail={"reason": "rate_limit"}, every=60)
            raise HTTPException(status_code=429, detail="Der er for mange forespørgsler. Prøv igen senere")
        _asked.append((now, who))
        key = secrets.token_urlsafe(32)
        g = {"id": secrets.token_hex(6), "name": name, "code": f"{secrets.randbelow(10000):04d}", "hash": _hash(key),
             "status": "pending", "level": "own", "created": int(now), "expires": 0, "extend": None, "chats": [], "sent": [], "log": []}
        data["guests"].append(g)
    security_log.record("guest_request", actor=name, ip=who, ok=True, detail={"guest_id": g["id"]})
    task = asyncio.create_task(push.tell(sprog.pick("Nogen vil låne din hub", "Someone wants to borrow your hub"), sprog.pick(f"{name} beder om adgang. Kode {g['code']}", f"{name} is asking for access. Code {g['code']}"), f"gaest-{g['id']}"))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"key": key, "code": g["code"]}


@router.get("/api/gaest/status")
def status(request: Request, response: Response):
    g = _guest(request)
    key = request.headers.get("x-gaest-key")
    if key and _live(g):
        response.set_cookie(COOKIE, key, max_age=400 * 86400 if g["expires"] >= FOREVER else max(HOURS) * 3600 * 4, httponly=True, samesite="lax", secure=is_https(request), path="/")
    out = _public(g)
    if g["status"] == "active" and not _live(g):
        out["status"] = "ended"
    return out


@router.post("/api/gaest/extend")
def ask_extend(body: dict[str, Any], request: Request):
    hours = int(body.get("hours") or 0)
    g = _guest(request)
    if not _live(g) or g["expires"] >= FOREVER or (hours not in HOURS and hours != PERMANENT):
        raise HTTPException(status_code=400, detail="Der kan ikke søges om forlængelse")
    with _state() as data:
        mine = _find(data, g["id"])
        mine["extend"] = hours
        _note(mine, "Søgte om permanent adgang" if hours == PERMANENT else f"Søgte om {_hours(hours)} mere")
    return {"ok": True}


@router.post("/api/gaest/leave")
async def leave(request: Request, response: Response):
    g = _guest(request)
    await end(g["id"], "Gæsten gik selv")
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


# --- Ejerens side ---

def _only_owner(request: Request, user: str = Depends(get_current_user)) -> str:
    if current(request):
        raise HTTPException(status_code=403, detail="Kun hubbens ejer")
    return user


@router.get("/api/guests")
def owner_list(_user: str = Depends(_only_owner)):
    data = _read()
    now = time.time()
    out = []
    for g in reversed(data["guests"]):
        if g["status"] == "pending" and now - g["created"] > PENDING_S:
            continue
        log = []
        for at, text in g.get("log", [])[-30:]:
            m = re.search(r" \(([0-9a-f]+)\)$", text)
            title = (load_chat(m[1]) or {}).get("title") if m else None
            log.append([at, f"{text[:m.start()]}: {title}" if m and title else text])
        row = {**_public(g), "log": log}
        if g.get("chat"):
            row["chat_title"] = (load_chat(g["chat"]) or {}).get("title") or ""
        if row["status"] == "active" and not _live(g):
            row["status"] = "ended"
        row["left"] = row["status"] == "ended" and gaesterum.kept(g["id"])
        out.append(row)
    return {"open": data["open"], "guests": out, "saved": data.get("saved", []), "now": int(now)}


@router.post("/api/guests/settings")
async def owner_settings(body: dict[str, Any], _user: str = Depends(_only_owner)):
    with _state() as data:
        data["open"] = bool(body.get("open"))
    return {"open": data["open"]}


@router.post("/api/guests/saved")
def save_connection(body: dict[str, Any], _user: str = Depends(_only_owner)):
    """Hubbe, man selv forbinder til. Gemmes her, så computer og telefon har den samme liste."""
    url = str(body.get("url") or "").strip().rstrip("/")
    if len(url) > 200 or not re.fullmatch(r"https?://[\w.\-\[\]:]+", url):
        raise HTTPException(status_code=400, detail="Adressen kan ikke læses")
    name = re.sub(r"[^\w .-]", "", str(body.get("name") or "")).strip()[:16]
    with _state() as data:
        rest = [c for c in data.get("saved", []) if c["url"] != url]
        data["saved"] = rest if body.get("remove") else [{"url": url, "name": name or "Anden hub"}, *rest][:MAX_SAVED]
    return {"saved": data["saved"]}


@router.post("/api/guests/{gid}/approve")
async def approve(gid: str, body: dict[str, Any], user: str = Depends(_only_owner)):
    hours, level, most = int(body.get("hours") or 0), body.get("level"), _most(body)
    if (hours not in HOURS and hours != PERMANENT) or level not in LEVELS:
        raise HTTPException(status_code=400, detail="Vælg tid og adgang")
    only = str(body.get("chat") or "") if level == "one" else ""
    if level == "one":
        chat = load_chat(only) if re.fullmatch(r"[a-f0-9]{6,24}", only) else None
        if not chat or chat.get("deleted") or chat.get("sync_hidden"):
            raise HTTPException(status_code=400, detail="Vælg den samtale, gæsten må være med i")
    room = await _make_room(gid, body, "pending") if level == "room" else None
    with _state() as data:
        g = _find(data, gid)
        if g["status"] != "pending" or time.time() - g["created"] > PENDING_S:
            raise HTTPException(status_code=409, detail="Forespørgslen gælder ikke længere")
        g.update(status="active", level="help" if level == "help" else "own", chat=only, chats=[only] if only else [], room=room, max=most, expires=FOREVER if hours == PERMANENT else int(time.time()) + hours * 3600)
        _note(g, "Fik permanent adgang" if hours == PERMANENT else f"Fik adgang i {_hours(hours)}")
        guest_name = g.get("name", "")
    security_log.record("guest_approve", actor=user, ok=True, detail={"guest_id": gid, "name": guest_name, "level": level, "hours": hours, "max": most})
    if only:  # gæsten kan se med fra nu af, så samtalen må ikke længere styre ejerens computer eller browser
        from app import styring

        await styring.guest_came(only)
    return {"ok": True}


def _most(body: dict[str, Any]) -> int:
    """Så mange beskeder må gæsten sende. 0 er uden grænse."""
    most = body.get("max") or 0
    if isinstance(most, bool) or not isinstance(most, int) or not 0 <= most <= MOST_MESSAGES:
        raise HTTPException(status_code=400, detail="Vælg, hvor mange beskeder gæsten må sende")
    return most


def _may_lend() -> list[dict[str, Any]]:
    """Projekter, der kan kopieres ind i et rum. Ikke de mapper, projekterne ligger i, og ikke noget med hubbens egne filer i."""
    from app.session_manager import list_projects

    data, home, out = DATA_DIR.resolve(), Path.home().resolve(), []
    for p in list_projects():
        real = Path(p["path"]).resolve()
        if not (p["name"].endswith(" (rod)") or data.is_relative_to(real) or home.is_relative_to(real) or real.is_relative_to(data)):
            out.append({k: p[k] for k in ("path", "name", "group")})
    return out


async def _make_room(gid: str, body: dict[str, Any], status: str) -> dict[str, str]:
    project = str(body.get("project") or "")
    found = next((p for p in await asyncio.to_thread(_may_lend) if p["path"] == project), None)
    if not found:
        raise HTTPException(status_code=400, detail="Vælg det projekt, gæsten må arbejde i")
    if _find(_read(), gid)["status"] != status:
        raise HTTPException(status_code=409, detail="Forespørgslen gælder ikke længere")
    try:
        if why := await asyncio.to_thread(gaesterum.can):
            raise gaesterum.RumFejl(why)
        await asyncio.to_thread(gaesterum.make, gid, project)
    except (gaesterum.RumFejl, OSError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"path": project, "name": found["name"]}


@router.get("/api/guests/room")
async def room_choices(_user: str = Depends(_only_owner)):
    why = await asyncio.to_thread(gaesterum.can)
    return {"why": why, "projects": [] if why else await asyncio.to_thread(_may_lend)}


@router.post("/api/guests/{gid}/room")
async def into_room(gid: str, body: dict[str, Any], _user: str = Depends(_only_owner)):
    """Flytter en gæst med fuld adgang ind i et lukket rum. Det, gæsten har i gang, stoppes."""
    if not _live(known(gid)) or known(gid)["level"] != "help":
        raise HTTPException(status_code=409, detail="Gæsten har ikke længere fuld adgang")
    room = await _make_room(gid, body, "active")
    with _state() as data:
        g = _find(data, gid)
        # Gæsten kan være gået eller smidt ud, mens projektet blev kopieret
        gone = not _live(g) or g["level"] != "help"
        if not gone:
            g.update(level="own", room=room)
            _note(g, f"Arbejder nu i et lukket rum med {room['name']}")
    if gone:
        if not g.get("room"):  # et rum, gæsten allerede bor i, bliver stående
            await _close_room(gid)
        raise HTTPException(status_code=409, detail="Gæsten har ikke længere fuld adgang")
    await _stop_work(g)
    return {"ok": True}


def _room_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc) if isinstance(exc, gaesterum.RumFejl) else "Gæstens filer kan ikke læses")


@router.get("/api/guests/{gid}/files")
async def room_files(gid: str, _user: str = Depends(_only_owner)):
    """Det, gæsten har ændret i sin kopi. Samme form som et svars ændringer, så det kan vises samme sted."""
    def work() -> dict[str, Any]:
        now = gaesterum.changed(gid)
        found = [(rel, gaesterum.entry(gid, rel, now)) for rel in sorted(now)[:changes.MAX_FILES]]
        return {"cwd": gaesterum.project(gid), "repo": False, "commands": False, "more": max(0, len(now) - changes.MAX_FILES),
                "files": [{**changes.summary(e["path"], e["edits"], e["why"]), "why": e["why"], "rel": rel, "undo": e["state"]} for rel, e in found]}

    try:
        _find(_read(), gid)
        return await asyncio.to_thread(work)
    except (gaesterum.RumFejl, OSError, ValueError, KeyError) as exc:
        raise _room_error(exc) from None


@router.get("/api/guests/{gid}/files/one")
async def room_file(gid: str, path: str, _user: str = Depends(_only_owner)):
    def work() -> dict[str, Any]:
        e = gaesterum.entry(gid, path, gaesterum.changed(gid, fresh=False))
        return {**changes.view(e["edits"], e["why"]), "undo": e["state"], "reason": e["reason"], "mark": changes.mark(e["edits"][0].get("after")), "from": ""}

    try:
        _find(_read(), gid)
        return await asyncio.to_thread(work)
    except (gaesterum.RumFejl, OSError, ValueError, KeyError) as exc:
        raise _room_error(exc) from None


@router.post("/api/guests/{gid}/files/fetch")
async def room_fetch(gid: str, body: dict[str, Any], _user: str = Depends(_only_owner)):
    try:
        _find(_read(), gid)
        await asyncio.to_thread(gaesterum.fetch, gid, str(body.get("path") or ""), str(body.get("mark") or ""))
    except (gaesterum.RumFejl, OSError, ValueError, KeyError) as exc:
        raise _room_error(exc) from None
    return {"ok": True}


@router.post("/api/guests/{gid}/limit")
def set_limit(gid: str, body: dict[str, Any], _user: str = Depends(_only_owner)):
    """Skifter grænsen, mens gæsten er inde. Der tælles forfra."""
    most = _most(body)
    with _state() as data:
        g = _find(data, gid)
        if not _live(g):
            raise HTTPException(status_code=409, detail="Adgangen er allerede slut")
        g.update(max=most, used=0)
        _note(g, f"Må sende {most} beskeder fra nu af" if most else "Må sende så mange beskeder, gæsten vil")
    return {"ok": True}


@router.post("/api/guests/{gid}/deny")
async def deny(gid: str, user: str = Depends(_only_owner)):
    await end(gid, "Afvist", "denied", actor=user)
    return {"ok": True}


@router.post("/api/guests/{gid}/end")
async def throw_out(gid: str, user: str = Depends(_only_owner)):
    await end(gid, "Smidt ud", actor=user)
    return {"ok": True}


@router.post("/api/guests/{gid}/extend")
def answer_extend(gid: str, body: dict[str, Any], _user: str = Depends(_only_owner)):
    hours = int(body.get("hours") or 0)
    if hours and hours not in HOURS and hours != PERMANENT:
        raise HTTPException(status_code=400, detail="Vælg en tid")
    with _state() as data:
        g = _find(data, gid)
        if not _live(g):
            raise HTTPException(status_code=409, detail="Adgangen er allerede slut")
        g["extend"] = None
        if hours:
            g["expires"] = FOREVER if hours == PERMANENT else min(FOREVER, g["expires"] + hours * 3600)
        _note(g, "Forlængelse afvist" if not hours else "Fik permanent adgang" if hours == PERMANENT else f"Forlænget {_hours(hours)}")
    return {"ok": True}
