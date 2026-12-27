"""Besked på telefonen, når et svar er klar (Web Push, RFC 8030, 8291 og 8292).

Kun telefonens egen push-server er med. Indholdet er krypteret, så den ikke kan læse det.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import fcntl
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import time
from pathlib import Path
from typing import Any, AsyncIterator, Iterator
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from app import filer, handover, sprog
from app.auth import get_current_user
from app.plain_text import clean

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
KEY_FILE = DATA_DIR / "push_vapid.pem"
STATE_FILE = DATA_DIR / "push.json"
LONG_ENOUGH = 20  # sekunder, før et færdigt svar er en besked værd
SEEN_FOR = 40  # siden melder sig hvert 15. sekund
MAX_DEVICES = 20
# iPhone-appen: så længe holdes et kald åbent, når der ikke sker noget. Det næste begynder i baggrunden, og det udskyder iOS.
# Derfor næsten så længe, som appen selv giver det (24 timer).
HOLD = 22 * 3600
APP_FOR = 86400  # så længe ligger en besked klar til iPhone-appen. Har den ikke ringet op så længe, regnes den ikke med
BEAT = 50  # et tegn undervejs, så en proxy ikke lukker et stille kald
_tasks: set[asyncio.Task[Any]] = set()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def available() -> bool:
    """Pakken mangler, hvis koden er lagt ind uden at hente nye pakker. Så virker alt andet stadig."""
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


# --- Nøgler og kryptering ---

def _public_bytes(private: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return private.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def vapid_key() -> Any:
    """Hubbens egen nøgle. Laves første gang og beholdes, ellers holder alle tilmeldinger op med at virke."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    if not KEY_FILE.exists():
        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = KEY_FILE.with_name(f"{KEY_FILE.name}.{secrets.token_hex(4)}.tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(pem)
        with contextlib.suppress(FileExistsError):
            os.link(tmp, KEY_FILE)  # har en anden lavet den imens, vinder den
        tmp.unlink()
    return serialization.load_pem_private_key(KEY_FILE.read_bytes(), None)


def encrypt(plain: bytes, p256dh: str, auth: str, private: Any = None, salt: bytes | None = None) -> bytes:
    """aes128gcm efter RFC 8291. `private` og `salt` gives kun med i prøverne."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def derive(secret: bytes, key_salt: bytes, info: bytes, length: int) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=length, salt=key_salt, info=info).derive(secret)

    private = private or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    theirs, ours = _unb64(p256dh), _public_bytes(private)
    shared = private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    ikm = derive(shared, _unb64(auth), b"WebPush: info\0" + theirs + ours, 32)
    key = derive(ikm, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(ikm, salt, b"Content-Encoding: nonce\0", 12)
    return salt + struct.pack(">IB", 4096, len(ours)) + ours + AESGCM(key).encrypt(nonce, plain + b"\x02", None)


def vapid_header(endpoint: str, subject: str, key: Any = None) -> str:
    """Viser push-serveren, hvem der sender (RFC 8292)."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    key = key or vapid_key()
    url = urlparse(endpoint)
    claims = {"aud": f"{url.scheme}://{url.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": subject}
    signed = ".".join(_b64(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    r, s = decode_dss_signature(key.sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={signed}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={_b64(_public_bytes(key))}"


# --- Tilmeldinger, ulæste og hvad der er fremme på en skærm ---

@contextlib.contextmanager
def _state() -> Iterator[dict[str, Any]]:
    """Læser og gemmer under lås. Under en opdatering kører to udgaver af hubben side om side."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(f"{STATE_FILE}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = filer.peek(STATE_FILE, {})
        data.setdefault("subs", {}), data.setdefault("unread", []), data.setdefault("seen", {})
        before = json.dumps(data)
        yield data
        if json.dumps(data) != before:
            with contextlib.suppress(filer.FilFejl):  # et svar må ikke gå galt, fordi listen over telefoner er ødelagt. Siden fortæller det
                filer.write(STATE_FILE, data)


def seen(device: str, chat_id: str, visible: bool, upto: int | None = None) -> int:
    """Siden melder, hvad der er fremme. Svarer med antal ulæste samtaler.
    `upto`: agenten arbejder stadig på skærmen, og det nyeste svar, der er vist, er herfra. Et nyere er altså ikke set."""
    now = time.time()
    with _state() as data:
        screens = _watched(data)
        before = screens.pop(device, None)
        # Den samtale, enheden lige har forladt, nåede også at være fremme, hvis den har meldt sig hele tiden.
        shown = {before["chat"]: before.get("upto")} if before and now - before["at"] < 20 else {}
        if visible:
            screens[device] = {"chat": chat_id, "at": int(now), "upto": upto}
            shown[chat_id] = upto
        news = data.get("news", {})
        data["unread"] = [c for c in data["unread"] if c not in shown or (shown[c] is not None and news.get(c, {}).get("last", 0) > shown[c])]
        data["seen"] = screens
        _tidy(data)
        return len(_unseen(data))


def _tidy(data: dict[str, Any]) -> None:
    data["unread"] = [c for c in data["unread"] if (DATA_DIR / "chats" / f"{c}.json").exists()]
    data["news"] = {c: n for c, n in data.get("news", {}).items() if c in data["unread"]}


def _watched(data: dict[str, Any]) -> dict[str, Any]:
    return {d: s for d, s in data.get("seen", {}).items() if time.time() - s["at"] < SEEN_FOR}


def _unseen(data: dict[str, Any]) -> list[str]:
    """De ulæste, bortset fra dem, der står fremme på en skærm. Siger skærmen ikke til, at svaret er set, kommer de med."""
    watched = {s["chat"] for s in _watched(data).values()}
    return [c for c in data.get("unread") or [] if c not in watched]


def _add(data: dict[str, Any], chat_id: str, failed: bool, asks: bool, at: int, note: dict[str, Any] | None = None) -> None:
    """`note` er beskeden til telefonen, hvis der er en. Den får et nummer, der altid stiger, også hvis filen er gået tabt."""
    data["unread"] = [*(c for c in data["unread"] if c != chat_id), chat_id]
    old = data.setdefault("news", {}).get(chat_id, {})
    if note:
        data["n"] = max(data.get("n", 0) + 1, int(time.time() * 1000))
        note = {**note, "n": data["n"]}
    else:
        note = old.get("note")
    data["news"][chat_id] = {"at": old.get("at", at), "last": at, "failed": failed, "asks": asks, **({"note": note} if note else {})}


def mark(chat_id: str, failed: bool = False) -> None:
    """Der er noget nyt i samtalen, men det er ikke en besked på telefonen værd."""
    with _state() as data:
        _add(data, chat_id, failed, False, int(time.time()))


def news() -> dict[str, dict[str, Any]]:
    """Samtaler med noget, brugeren ikke har set: siden hvornår, til hvornår, og om det gik galt eller venter på svar.
    Det er her, alle enheder får deres blå prikker fra."""
    data = filer.peek(STATE_FILE, {})
    known = data.get("news") or {}
    return {c: {"at": 0, "last": 0, "failed": False, "asks": False, **known.get(c, {})} for c in _unseen(data)}


def all_seen(upto: dict[str, int]) -> None:
    """Set til og med det tidspunkt, der stod på skærmen. Er der kommet et svar mere siden, er samtalen stadig ulæst."""
    with _state() as data:
        news = data.get("news", {})
        data["unread"] = [c for c in data["unread"] if c not in upto or news.get(c, {}).get("last", 0) > upto[c]]
        _tidy(data)


def forget(chat_id: str) -> None:
    """Samtalen er lagt væk og tæller ikke med mere."""
    with _state() as data:
        data["unread"] = [c for c in data["unread"] if c != chat_id]
        _tidy(data)


# --- Afsendelse ---

async def _post(sub: dict[str, Any], message: dict[str, Any], topic: str) -> int:
    body = encrypt(json.dumps(message, ensure_ascii=False).encode(), sub["p256dh"], sub["auth"])
    headers = {
        "Authorization": vapid_header(sub["endpoint"], sub["origin"]), "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream", "TTL": "86400", "Urgency": "high", "Topic": topic,
    }
    async with httpx.AsyncClient(timeout=15) as client:
        status = (await client.post(sub["endpoint"], content=body, headers=headers)).status_code
    if status in (404, 410):  # telefonen har meldt fra
        with _state() as data:
            data["subs"].pop(sub["endpoint"], None)
    elif status >= 300:
        print(f"[AI-CLI-Hub] Beskeden blev afvist af push-serveren ({status})", flush=True)
    return status


def first_line(content: str, limit: int = 140) -> str:
    """Den første linje med tekst, uden tegn til opstilling."""
    text = re.sub(r"```.*?(```|$)", " ", clean(str(content))[:4000], flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    for line in text.splitlines():
        line = " ".join(re.sub(r"[*`~]|^\s*([#>|-]+|\d+\.)\s*", "", line).split())
        if re.search(r"\w", line):
            return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
    return ""


async def notify(chat_id: str, title: str, answer: dict[str, Any], failed: bool = False, planned: bool = False) -> None:
    steps = [s for p in answer.get("parts") or [] for s in p.get("steps") or []]
    from app import spoerg
    asked = spoerg.in_text(str(answer.get("content") or ""))
    asks = bool(asked) or (bool(steps) and steps[-1].get("kind") == "ask" and not steps[-1].get("qa"))
    at = int(answer.get("created_at") or time.time())
    text = first_line(answer.get("content", ""))
    if failed:
        text = f"{sprog.pick('Noget gik galt.', 'Something went wrong.')} {first_line(sprog.known(str(answer.get('content', '')).replace('⚠️', '').strip()), 110)}".strip()
    elif asks:
        text = f"{sprog.pick('Venter på dit svar.', 'Waiting for your answer.')} {asked or text}".strip()
    message = {"title": first_line(title, 60) or "AI CLI Hub", "body": text or sprog.pick("Svaret er klar", "The answer is ready"), "chat": chat_id}
    worth_it = failed or asks or planned or (answer.get("duration_ms") or 0) >= LONG_ENOUGH * 1000
    with _state() as data:
        _add(data, chat_id, failed, asks, at, message if worth_it else None)
        first = _watched(data)
    if not worth_it:
        return
    _wake()
    if not available():
        return
    # Står samtalen fremme på en skærm, siger den til, når svaret er set. Er en skærm faldet ud, får den beskeden lidt senere.
    done: set[str] = set()
    began = time.monotonic()
    while True:
        with _state() as data:
            screens, unseen = _watched(data), _unseen(data)
            if data["news"].get(chat_id, {}).get("last") != at:  # set, eller der er kommet et nyere svar
                return
            subs = [s for s in data["subs"].values() if s["device"] not in done]
        if not subs:
            return
        now = []
        for sub in subs if chat_id in unseen else []:
            before, screen = first.get(sub["device"]), screens.get(sub["device"])
            if before and screen and screen["at"] == before["at"]:
                continue  # har ikke meldt sig siden: i live eller faldet ud?
            done.add(sub["device"])
            # Har den meldt sig med en anden samtale fremme, er appen åben og viser den blå prik.
            if not screen and (not before or before["chat"] == chat_id or time.time() - before["at"] >= SEEN_FOR):
                now.append(sub)
        results = await asyncio.gather(*(_post(s, {**message, "badge": len(unseen)}, chat_id) for s in now), return_exceptions=True)
        for err in (r for r in results if isinstance(r, Exception)):
            print(f"[AI-CLI-Hub] Beskeden kunne ikke sendes: {err}", flush=True)
        await asyncio.sleep(2 if time.monotonic() - began < 120 else 15)  # en skærm kan stå fremme hele dagen uden at vise svaret


# --- iPhone-appen ---
# Den kan ikke få web push. I stedet holder telefonen ét kald åbent, som får svar, når der er noget at fortælle.

_waiting: dict[str, asyncio.Event] = {}  # én pr. enhed


def _wake() -> None:
    for event in _waiting.values():
        event.set()


def hang_up() -> None:
    """Hubben skifter udgave. Telefonen ringer selv op igen til den nye."""
    for device in list(_waiting):
        _waiting.pop(device).set()


def _notes_after(after: int) -> tuple[dict[str, Any], bool, bool]:
    """Det, telefonen skal have nu, om nummeret var ukendt, og om en skærm er ved at vise noget, der så ikke gives besked om endnu."""
    with _state() as data:
        unseen, n = _unseen(data), data.get("n", 0)
        if after < 0 or after > n:  # telefonen er ny her og begynder ved det nyeste
            return {"cursor": n, "unread": unseen, "notices": []}, True, False
        notes = [x["note"] for x in data.get("news", {}).values() if x.get("note", {}).get("n", 0) > after]
        ready = sorted((dict(x) for x in [*(x for x in notes if x["chat"] in unseen), *(t for t in data.get("told", []) if t["n"] > after)]), key=lambda x: x["n"])
        held = [x for x in notes if x["chat"] not in unseen]
        cursor = n
        if held and ready:  # det, der venter, får et nyt nummer, så det ikke springes over
            for note in held:
                data["n"] = note["n"] = data["n"] + 1
        elif held:
            cursor = min(x["n"] for x in held) - 1
    return {"cursor": cursor, "unread": unseen, "notices": ready}, False, bool(held)


async def _until_news(request: Request, device: str, after: int, hold: bool) -> AsyncIterator[str]:
    end, mine = time.monotonic() + HOLD, asyncio.Event()
    if hold:
        if old := _waiting.get(device):
            old.set()  # telefonen har skiftet net og ringet op igen
        _waiting[device] = mine
    here = True
    _app_seen(device)
    try:
        while True:
            mine.clear()
            try:  # er der logget ud imens, får telefonen ikke mere at vide
                await asyncio.to_thread(get_current_user, request)
            except HTTPException:
                here = False
                yield json.dumps({"stop": True})
                return
            answer, new_here, held = await asyncio.to_thread(_notes_after, after)
            left = end - time.monotonic()
            if new_here or answer["notices"] or not hold or left <= 0 or _waiting.get(device) is not mine:
                yield json.dumps(answer, ensure_ascii=False)
                return
            # En skærm kan falde ud, og en ældre udgave af hubben kan være ved at gøre svar færdige. Ingen af dem siger til her.
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(mine.wait(), min(5 if held or handover.old_alive() else BEAT, left))
            yield " "
    finally:
        if _waiting.get(device) is mine:
            del _waiting[device]
        _app_seen(device, here)


# Planlagte opgaver, der er i gang: skal der kun gives besked, hvis der er noget at sige, og gik det galt?
planned_chats: dict[str, dict[str, bool]] = {}
NOTHING = "Intet at melde"
NOTHING_EN = "Nothing to report"


def _app_seen(device: str, here: bool = True) -> None:
    """Husker, hvilke iPhone-apps der henter beskeder. De er ikke tilmeldt som de andre."""
    with _state() as data:
        apps = {d: at for d, at in data.get("apps", {}).items() if time.time() - at < APP_FOR and d != device}
        data["apps"] = {**apps, **({device: int(time.time())} if here else {})}


def _apps(data: dict[str, Any]) -> bool:
    return bool(_waiting) or any(time.time() - at < APP_FOR for at in data.get("apps", {}).values())


def has_phones() -> bool:
    """Er der nogen, der får beskeder?"""
    with _state() as data:
        return bool(data["subs"] and available()) or _apps(data)


async def tell(title: str, body: str, topic: str = "hub", link: str = "") -> bool:
    """En besked til ejerens telefoner, som ikke hører til en samtale. link: siden, der åbnes ved et tryk.
    En ny besked med samme topic afløser den forrige, så hver slags besked og hver gæst har sit eget. Svarer, om mindst én enhed tog imod. iPhone-appen henter den selv bagefter."""
    topic = re.sub(r"[^A-Za-z0-9_-]", "-", topic)[:32]  # længere eller med andre tegn afviser push-serveren
    with _state() as data:
        subs, now, took = list(data["subs"].values()), int(time.time()), _apps(data)
        # Også til iPhone-appen. Den kender mærket fra sin prøvebesked og åbner derfor ingen samtale, når der trykkes.
        data["n"] = max(data.get("n", 0) + 1, now * 1000)
        data["told"] = [*(t for t in data.get("told", [])[-4:] if now - t["at"] < APP_FOR and t.get("topic") != topic), {"title": title, "body": body, "chat": "proeve", "n": data["n"], "at": now, "topic": topic, **({"link": link} if link else {})}]
    _wake()
    for one in subs:
        try:
            took = 200 <= await _post(one, {"title": title, "body": body, "chat": "", "link": link, "topic": topic}, topic) < 300 or took
        except Exception as exc:
            print(f"[AI-CLI-Hub] Beskeden kunne ikke sendes: {exc}", flush=True)
    return took


def is_nothing(content: str) -> bool:
    """Kun når det er hele svaret. "Intet at melde på server 1. Server 2 er nede." er en besked værd."""
    return " ".join(re.findall(r"\w+", content)).lower() in (NOTHING.lower(), NOTHING_EN.lower())


def answer_done(chat_id: str, title: str, answer: dict[str, Any], failed: bool = False) -> None:
    """Kaldes, når et svar er færdigt. Sender i baggrunden, så svaret aldrig venter på det."""
    planned = planned_chats.get(chat_id)
    if planned:
        planned["failed"] = failed
    if planned and planned["only_news"] and not failed and is_nothing(answer.get("content", "")):
        return
    from app.chat_manager import is_archived, load_chat
    chat = load_chat(chat_id) or {}
    if chat.get("part_of") or is_archived(chat):  # en af holdets egne samtaler, eller lagt i arkivet, mens der blev svaret
        return

    async def run() -> None:
        try:
            await notify(chat_id, title, answer, failed, bool(planned))
        except Exception as exc:
            print(f"[AI-CLI-Hub] Beskeden kunne ikke sendes: {exc}", flush=True)

    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# --- Siden ---

router = APIRouter()


class SubscribeBody(BaseModel):
    endpoint: str
    p256dh: str
    auth: str
    device: str
    origin: str


class SeenBody(BaseModel):
    device: str
    chat_id: str = ""
    visible: bool = False
    upto: int | None = None


class EndpointBody(BaseModel):
    endpoint: str


_BLOCKED_V4_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT / Tailscale
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
)
_BLOCKED_V6_NETS = (
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("2002::/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa")


def _is_public_ip(ip_str: str) -> bool:
    try:
        from app import pictures
        if hasattr(pictures, "is_public_ip"):
            return bool(pictures.is_public_ip(ip_str))
    except Exception:
        pass
    raw = str(ip_str).strip()
    if not raw or "%" in raw:
        return False
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr.teredo is not None or addr.sixtofour is not None:
            return False
        elif any(addr in net for net in _BLOCKED_V6_NETS):
            return False
    if isinstance(addr, ipaddress.IPv4Address) and any(addr in net for net in _BLOCKED_V4_NETS):
        return False
    return bool(addr.is_global and not addr.is_multicast and not addr.is_private and not addr.is_loopback and not addr.is_link_local and not addr.is_reserved and not addr.is_unspecified)


def _valid_endpoint(endpoint: str) -> bool:
    if not endpoint or len(endpoint) >= 2000:
        return False
    try:
        url = urlparse(endpoint)
    except ValueError:
        return False
    if url.scheme != "https" or url.username or url.password:
        return False
    host = (url.hostname or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return False
    if "%" in host:
        return False
    # Afvis direkte IPv4/IPv6-adresser og alternative tal/octal/hex-notationer i private/LAN/CGNAT/loopback/link-local-områder.
    try:
        ipaddress.ip_address(host)
        return _is_public_ip(host)
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(host)
        return _is_public_ip(str(ipaddress.IPv4Address(packed)))
    except OSError:
        pass
    if "." not in host:
        return False
    return bool(re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host))


@router.get("/sw.js", include_in_schema=False)
async def service_worker():
    # Skal ligge på roden for at måtte styre hele siden. Den rummer ingen hemmeligheder og kræver ikke login.
    return FileResponse(Path(__file__).parent / "static" / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/api/push")
def api_push(_user: str = Depends(get_current_user)):
    return {"available": available(), "key": _b64(_public_bytes(vapid_key())) if available() else ""}


@router.post("/api/push/subscribe")
def api_push_subscribe(body: SubscribeBody, _user: str = Depends(get_current_user)):
    try:
        ok = _valid_endpoint(body.endpoint) and len(_unb64(body.p256dh)) == 65 and len(_unb64(body.auth)) == 16
    except ValueError:
        ok = False
    if not ok or not available():
        raise HTTPException(status_code=400, detail="Telefonens tilmelding kunne ikke bruges")
    with _state() as data:
        # Én tilmelding pr. enhed. Den gamle ryger, når telefonen får en ny adresse.
        subs = {e: s for e, s in data["subs"].items() if s["device"] != body.device}
        subs[body.endpoint] = body.model_dump()
        data["subs"] = dict(list(subs.items())[-MAX_DEVICES:])
    return {"ok": True}


@router.post("/api/push/unsubscribe")
def api_push_unsubscribe(body: EndpointBody, _user: str = Depends(get_current_user)):
    with _state() as data:
        data["subs"].pop(body.endpoint, None)
    return {"ok": True}


@router.post("/api/push/test")
async def api_push_test(body: EndpointBody, _user: str = Depends(get_current_user)):
    with _state() as data:
        sub = data["subs"].get(body.endpoint)
        badge = len(data["unread"])
    if not sub or not available():
        raise HTTPException(status_code=404, detail="Denne enhed er ikke tilmeldt. Slå beskeder fra og til igen.")
    try:
        status = await _post(sub, {"title": "AI CLI Hub", "body": sprog.pick("Sådan ser det ud, når et svar er klar.", "This is what it looks like when an answer is ready."), "chat": "", "badge": badge}, "proeve")
    except httpx.HTTPError:
        status = 0
    if not 200 <= status < 300:
        raise HTTPException(status_code=502, detail="Telefonens push-server tog ikke imod beskeden. Slå beskeder fra og til igen.")
    return {"ok": True}


@router.post("/api/push/seen")
def api_push_seen(body: SeenBody, _user: str = Depends(get_current_user)):
    return {"unread": seen(body.device[:40], body.chat_id[:40], body.visible, body.upto)}


@router.get("/api/push/wait")
async def api_push_wait(request: Request, device: str, after: int = -1, hold: bool = True, _user: str = Depends(get_current_user)):
    """Svarer, når der er noget nyt efter `after`. `cursor` i svaret er det næste `after`."""
    device = device[:40]
    if hold and device not in _waiting and len(_waiting) >= MAX_DEVICES:
        raise HTTPException(status_code=503, detail="Der er allerede for mange telefoner, der venter")
    return StreamingResponse(_until_news(request, device, after, hold), media_type="application/json",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
