from __future__ import annotations

import asyncio
import fcntl
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException, Request, WebSocket
from fastapi.requests import HTTPConnection
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers

from app.handover import RELAY_FLAG

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
AUTH_FILE = DATA_DIR / "auth.json"
SESSION_COOKIE = "ai_hub_session"
SESSION_TTL = 60 * 60 * 24 * 30  # 30 dage
TRUSTED_PROXY_HEADER = os.environ.get("AI_HUB_TRUSTED_PROXY_HEADER", "").strip()
TRUSTED_PROXY_SECRET = os.environ.get("AI_HUB_TRUSTED_PROXY_SECRET", "").strip()
TRUSTED_PROXY_SECRET_HEADER = os.environ.get("AI_HUB_TRUSTED_PROXY_SECRET_HEADER", "X-AI-Hub-Proxy-Secret").strip()
TAILSCALE_FILE = DATA_DIR / "tailscale.json"  # valgene fra siden, skrives af tailscale_manager
_sso_env = os.environ.get("AI_HUB_TAILSCALE_SSO", "").strip().lower()
TAILSCALE_SSO_ENV = _sso_env in ("1", "true", "yes") if _sso_env else None
TAILSCALE_ALLOW_USERS = {
    u.strip().lower() for u in os.environ.get("AI_HUB_TAILSCALE_ALLOW", "").split(",") if u.strip()
}
_ts_config: tuple[int, dict[str, Any]] = (0, {})


def tailscale_config() -> dict[str, Any]:
    global _ts_config
    try:
        stamp = TAILSCALE_FILE.stat().st_mtime_ns
        if stamp != _ts_config[0]:
            _ts_config = (stamp, dict(json.loads(TAILSCALE_FILE.read_text(encoding="utf-8"))))
    except FileNotFoundError:
        _ts_config = (0, {})
    except (OSError, ValueError, TypeError):
        pass  # filen er ved at blive skrevet: brug det, der blev læst sidst
    return _ts_config[1]


def tailscale_sso_on() -> bool:
    return bool(tailscale_config().get("sso", True)) if TAILSCALE_SSO_ENV is None else TAILSCALE_SSO_ENV


def _tailscale_allowed(login: str) -> bool:
    """Ejeren af hubbens Tailscale-enhed (eller listen i miljøet) og dem, der er tilføjet på siden."""
    cfg = tailscale_config()
    chosen = TAILSCALE_ALLOW_USERS | {str(u).lower() for u in cfg.get("allow") or []}
    owner = str(cfg.get("owner") or "").lower()
    return login.lower() in (TAILSCALE_ALLOW_USERS or {owner} - {""}) | chosen


def _pbkdf2_hash(password: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 200_000)
    return dk.hex()


class AuthUnreadable(HTTPException):
    """Login-filen findes, men kan ikke bruges. Så må der ikke laves en ny bruger oven i den."""

    def __init__(self, text: str) -> None:
        super().__init__(status_code=503, detail=text)


class WrongPassword(HTTPException):
    pass


@contextmanager
def _locked() -> Iterator[None]:
    """To kald må ikke læse, ændre og gemme filen oven i hinanden."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(f"{AUTH_FILE}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _read_auth() -> dict[str, Any] | None:
    """None kun når filen ikke findes."""
    try:
        raw = AUTH_FILE.read_bytes()
        stamp = int(AUTH_FILE.stat().st_mtime)
    except FileNotFoundError:
        return None
    except OSError as exc:
        print(f"[AI-CLI-Hub] Login-filen kan ikke læses: {exc}", flush=True)
        raise AuthUnreadable("Hubben kan ikke læse filen med dit login lige nu. Prøv igen om lidt. Bliver det ved, så se efter på serveren, om disken er fuld eller låst.")
    try:
        data = json.loads(raw)
        if all(isinstance(data[k], str) and data[k] for k in ("username", "salt", "password_hash")) and bytes.fromhex(data["salt"]):
            return data
    except (ValueError, KeyError, TypeError):
        pass
    copy = AUTH_FILE.with_name(f"{AUTH_FILE.name}.ødelagt-{stamp}")  # samme navn hver gang, så der kun bliver én kopi
    if not copy.exists():
        try:
            _write(copy, raw)
            print(f"[AI-CLI-Hub] Login-filen {AUTH_FILE} er ødelagt. En kopi ligger i {copy.name}", flush=True)
        except OSError as exc:
            print(f"[AI-CLI-Hub] Login-filen {AUTH_FILE} er ødelagt og kunne ikke kopieres: {exc}", flush=True)
    raise AuthUnreadable(f"Filen med dit login er ødelagt, så ingen kan logge ind. Læg en sikkerhedskopi af {AUTH_FILE.name} tilbage i hubbens datamappe. Har du ingen, så slet filen. Så laver hubben et nyt login, og koden er den fra opsætningen eller står i hubbens log. En kopi af den ødelagte fil ligger ved siden af.")


def _write(path: Path, raw: bytes) -> None:
    """Enten den gamle eller den nye fil, aldrig en halv, heller ikke efter et strømsvigt."""
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    except OSError:
        pass  # nogle drev kan ikke det, og filen er på plads
    finally:
        os.close(folder)


def _first_auth() -> dict[str, Any]:
    init_user = os.environ.get("AI_HUB_INIT_USER", "aihub").strip() or "aihub"
    init_pass = os.environ.get("AI_HUB_INIT_PASSWORD", "").strip()
    generated = not init_pass
    if generated:
        init_pass = secrets.token_urlsafe(12)
    salt = secrets.token_hex(16)
    data = {
        "username": init_user,
        "salt": salt,
        "password_hash": _pbkdf2_hash(init_pass, salt),
        "secret_key": secrets.token_hex(32),
        "created_at": int(time.time()),
        "sessions": {},
        "first_password": True,  # fra opsætningen, til der er valgt en egen
    }
    _save_auth(data)
    if generated:  # en, brugeren selv har valgt, må aldrig stå i loggen
        print(f"[AI-CLI-Hub] Oprettet initial bruger '{init_user}' med adgangskode: {init_pass}", flush=True)
    return data


def _load_auth() -> dict[str, Any]:
    data = _read_auth()
    if data is None:
        with _locked():
            data = _read_auth() or _first_auth()
    return data


def _save_auth(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _write(AUTH_FILE, json.dumps(data, indent=2).encode())


@contextmanager
def _change() -> Iterator[dict[str, Any]]:
    _load_auth()  # laver filen, hvis den mangler. Det tager selv låsen
    with _locked():
        data = _read_auth() or _first_auth()
        before = json.dumps(data)
        yield data
        if time.monotonic() - _BORN > HASH_AFTER:
            data["sessions"] = {_key(k): v for k, v in data.get("sessions", {}).items()}
        if json.dumps(data) != before:
            _save_auth(data)


def ensure_auth_initialized() -> None:
    try:
        _load_auth()
    except AuthUnreadable:
        pass  # siden skal stadig kunne åbnes og sige, hvad der er galt


def auth_problem() -> str:
    try:
        _load_auth()
        return ""
    except AuthUnreadable as exc:
        return str(exc.detail)


def verify_credentials(username: str, password: str) -> bool:
    data = _load_auth()
    # Koden regnes altid ud, så svartiden ikke røber, om brugernavnet findes.
    right = hmac.compare_digest(data["password_hash"], _pbkdf2_hash(password, data["salt"]))
    return hmac.compare_digest(username.strip().encode(), data["username"].encode()) and right


def local_username() -> str:
    """Navnet til hubbens eget login. Det kan være et andet end den bruger, en proxy eller Tailscale melder ind."""
    return _load_auth()["username"]


def first_password() -> bool:
    return bool(_load_auth().get("first_password"))


# --- Logins ---
# Filen har kun et aftryk af nøglen i cookien, så ingen kan logge ind med det, der står i den. Ældre logins står med selve
# nøglen, til denne udgave har kørt lidt: går en opdatering galt, og den forrige tager over igen, kender den kun dem.

_BORN = time.monotonic()
HASH_AFTER = 600
SEEN_EVERY = 300
_seen_at: dict[str, float] = {}


def _key(token: str) -> str:
    return token if re.fullmatch(r"[0-9a-f]{64}", token) else hashlib.sha256(token.encode()).hexdigest()


def _session(data: dict[str, Any], token: str | None) -> tuple[str, dict[str, Any]] | None:
    """Der, hvor cookiens login står i filen, hvis det stadig gælder. Et aftryk fra filen kan ikke selv bruges som cookie."""
    if not token or _key(token) == token:
        return None
    for name in (_key(token), token):
        found = data.get("sessions", {}).get(name)
        if found and found.get("exp", 0) >= int(time.time()):
            return name, found
    return None


def device_name(agent: str) -> str:
    """»Chrome på Windows« ud fra det, browseren fortæller om sig selv. Tom for programmer uden en side."""
    if "AICLIHubApp" in agent:
        return "Appen på iPad" if "iPad" in agent else "Appen på iPhone"
    system = next((name for mark, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                           ("CrOS", "Chromebook"), ("Mac OS X", "Mac"), ("Linux", "Linux")) if mark in agent), "")
    browser = next((name for mark, name in (("Edg", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"), ("Firefox/", "Firefox"),
                                            ("FxiOS", "Firefox"), ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari")) if mark in agent), "")
    return f"{browser} på {system}" if browser and system else browser or system


def create_session(username: str, agent: str = "") -> str:
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    with _change() as data:
        # Ryd udløbne sessioner
        sessions = {k: v for k, v in data.get("sessions", {}).items() if v.get("exp", 0) > now}
        sessions[_key(token)] = {"user": username, "iat": now, "exp": now + SESSION_TTL, "seen": now, "name": device_name(agent)}
        data["sessions"] = sessions
    return token


def _used(token: str, agent: str) -> None:
    """Husker, hvornår loginnet sidst blev brugt. Højst hvert femte minut, så filen ikke skrives hele tiden."""
    key = _key(token)
    if time.monotonic() - _seen_at.get(key, -SEEN_EVERY) < SEEN_EVERY:
        return
    if len(_seen_at) > 1000:
        _seen_at.clear()
    _seen_at[key] = time.monotonic()
    try:
        with _change() as data:
            if found := _session(data, token):
                found[1].update(seen=int(time.time()), name=found[1].get("name") or device_name(agent))
    except (OSError, HTTPException):
        pass  # en fuld disk må ikke lukke nogen ude


def revoke_session(token: str | None) -> bool:
    """False, når cookien ikke var et gyldigt login. Så er der heller ikke noget at lukke."""
    if not _session(_load_auth(), token):
        return False
    with _change() as data:
        found = _session(data, token)
        if found:
            del data["sessions"][found[0]]
    return bool(found)


def devices(token: str | None) -> list[dict[str, Any]]:
    data, now = _load_auth(), time.time()
    mine = _session(data, token)
    rows = [{"id": _key(k)[:16], "name": v.get("name") or "Ukendt enhed", "seen": v.get("seen") or v.get("iat") or 0, "here": bool(mine) and k == mine[0]}
            for k, v in data.get("sessions", {}).items() if v.get("exp", 0) >= now]
    return sorted(rows, key=lambda r: (not r["here"], -r["seen"]))


def revoke_devices(token: str | None, device: str = "") -> int:
    """Logger én enhed ud, eller uden `device` alle andre end den, der spørger."""
    with _change() as data:
        mine = _session(data, token)
        gone = [k for k in data.get("sessions", {}) if (_key(k)[:16] == device if device else not mine or k != mine[0])]
        for k in gone:
            del data["sessions"][k]
    return len(gone)


# Et tegn til en browser om, at ejeren har været logget ind fra den. Det giver ikke adgang, men den har sin egen grænse
# for forkerte adgangskoder, så en fremmed, der gætter løs, ikke kan spærre for ejeren. Se login_guard.py.
KNOWN_COOKIE = "ai_hub_kendt"


def _known_sign(device: str) -> str:
    return hmac.new(_load_auth().get("secret_key", "").encode(), f"kendt:{device}".encode(), hashlib.sha256).hexdigest()


def new_known() -> str:
    device = secrets.token_hex(8)
    return f"{device}.{_known_sign(device)}"


def known_device(conn: HTTPConnection) -> str:
    device, _, sign = (conn.cookies.get(KNOWN_COOKIE) or "").partition(".")
    return device if re.fullmatch(r"[0-9a-f]{16}", device) and _load_auth().get("secret_key") and hmac.compare_digest(sign.encode(), _known_sign(device).encode()) else ""


def change_password(current_password: str, new_password: str | None = None, new_username: str | None = None) -> None:
    with _change() as data:
        if not hmac.compare_digest(data["password_hash"], _pbkdf2_hash(current_password, data["salt"])):
            raise WrongPassword(status_code=400, detail="Nuværende adgangskode er forkert")
        changed = False
        if new_username and new_username.strip() and new_username.strip() != data["username"]:
            data["username"] = new_username.strip()
            changed = True
        if new_password:
            if len(new_password) < 8:
                raise HTTPException(status_code=400, detail="Ny adgangskode skal være mindst 8 tegn")
            salt = secrets.token_hex(16)
            data["salt"] = salt
            data["password_hash"] = _pbkdf2_hash(new_password, salt)
            data.pop("first_password", None)
            changed = True
        if not changed:
            raise HTTPException(status_code=400, detail="Ingen ændringer angivet")
        data["sessions"] = {}


def _check_trusted_proxy(headers: Any) -> str | None:
    # Uden en delt hemmelighed kan enhver på netværket selv sende headeren, så begge dele kræves.
    if not TRUSTED_PROXY_HEADER or not TRUSTED_PROXY_SECRET:
        return None
    proxy_user = headers.get(TRUSTED_PROXY_HEADER)
    if not proxy_user:
        return None
    provided = headers.get(TRUSTED_PROXY_SECRET_HEADER, "")
    if not hmac.compare_digest(provided.encode(), TRUSTED_PROXY_SECRET.encode()):
        return None
    return proxy_user.strip()


def validate_token(token: str | None) -> str | None:
    try:
        found = _session(_load_auth(), token) if token else None
    except AuthUnreadable:
        return None
    return found[1].get("user") if found else None


# --- Åbne forbindelser ---
# Login tjekkes kun, når en terminal eller en skærm åbnes. Derfor huskes det, hvilket login den blev åbnet med.

_lines: dict[asyncio.Event, str] = {}


@contextmanager
def open_line(websocket: WebSocket) -> Iterator[asyncio.Event]:
    """Giver et signal, der tændes, når loginnet er logget ud. Åbnes før login tjekkes, så intet slipper imellem."""
    token, gone = websocket.cookies.get(SESSION_COOKIE), asyncio.Event()
    if token and validate_token(token):  # uden cookie er det Tailscale eller en proxy, som ikke kan logges ud her
        _lines[gone] = token
    try:
        yield gone
    finally:
        _lines.pop(gone, None)


def close_lines() -> None:
    for gone, token in list(_lines.items()):
        if not validate_token(token):
            gone.set()


_LOOPBACK = ("127.0.0.1", "::1")
TAILSCALED_SOCKET = "/var/run/tailscale/tailscaled.sock"


class _Tailscaled(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(TAILSCALED_SOCKET)


def _from_inside(conn: HTTPConnection) -> bool:
    """True, når kaldet kommer fra containeren selv eller gennem Tailscale Serve.

    Når Tailscale kører inde i containeren, ser også direkte kald fra andre Tailscale-enheder ud til at komme
    fra 127.0.0.1. Kun Tailscale selv kender forskel, så den bliver spurgt (404 = ikke fra en anden enhed).
    """
    client = conn.client
    if not client or client.host not in _LOOPBACK:
        return False
    if not os.path.exists(TAILSCALED_SOCKET):
        return True
    addr = f"[{client.host}]:{client.port}" if ":" in client.host else f"{client.host}:{client.port}"
    for _ in range(3):  # har serveren travlt, kan Tailscale være længe om at svare. Uden svar er det altid et nej
        ts = _Tailscaled("local-tailscaled.sock", timeout=2)
        try:
            ts.request("GET", f"/localapi/v0/whois?addr={addr}&proto=tcp")
            return ts.getresponse().status == 404
        except (OSError, http.client.HTTPException):
            continue
        finally:
            ts.close()
    return False


# Headers som en proxy (Tailscale Serve, Caddy, Nginx) sætter. Findes en af dem, er kaldet
# ikke et direkte lokalt kald fra containeren, selv om forbindelsen kommer fra 127.0.0.1.
_PROXY_MARKERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip", "tailscale-user-login")


def is_direct_local(conn: HTTPConnection) -> bool:
    """True kun for processer inde i containeren, der kalder hubben direkte uden proxy."""
    return not any(conn.headers.get(name) for name in _PROXY_MARKERS) and _from_inside(conn)


def _own_page(headers: Any) -> bool:
    """En fremmed hjemmeside i browseren må ikke kunne sende kald med brugerens login.

    Kun browsere sender disse to linjer, og en side kan ikke selv ændre dem. Programmer og kommandoer har dem ikke.
    """
    origin = headers.get("origin")
    if not origin or headers.get("sec-fetch-site") == "same-origin":  # browseren har selv sammenlignet, også når en proxy skjuler adressen
        return True
    page = urlparse(origin)
    port = {"http": ":80", "https": ":443"}.get(page.scheme, "")
    names = [n.strip().lower() for name in ("host", "x-forwarded-host") for n in (headers.get(name) or "").split(",")]
    return bool(page.netloc) and page.netloc.lower().removesuffix(port) in {n.removesuffix(port) for n in names}


# Udvidelsen til browseren har altid en fremmed afsender. Den viser sin egen nøgle, og cookien bliver ikke brugt dér.
_OWN_KEY = ("/ws/browser", "/api/browser/")


def page_allowed(scope: Any) -> bool:
    """Det ene sted, der afgør, om en side må ændre noget eller åbne en forbindelse. Gælder alle adresser, også nye."""
    if scope["type"] == "http" and scope["method"] in ("GET", "HEAD", "OPTIONS") or scope["path"].startswith(_OWN_KEY):
        return True
    return _own_page(Headers(scope=scope))


class OwnPageOnly:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket") or page_allowed(scope):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 4403})
        text = "Kaldet kom fra en anden side end hubbens egen. Åbn hubben på dens egen adresse. Går du gennem en proxy, skal den sende adressen med videre (X-Forwarded-Host)."
        await JSONResponse({"detail": text}, status_code=403)(scope, receive, send)


def tailscale_login(conn: HTTPConnection) -> str | None:
    """Den Tailscale-bruger, som Tailscale Serve har godkendt, eller None."""
    login = (conn.headers.get("tailscale-user-login") or "").strip()
    if not login or not tailscale_sso_on() or not _tailscale_allowed(login):
        return None
    # Kræver at uvicorn kører med --no-proxy-headers, ellers kan X-Forwarded-For forfalske afsenderen.
    return login if _own_page(conn.headers) and _from_inside(conn) else None


def _check_tailscale_sso(conn: HTTPConnection) -> str | None:
    login = tailscale_login(conn)
    return login and ((conn.headers.get("tailscale-user-name") or "").strip() or login.split("@")[0])


def get_current_user(request: Request) -> str:
    if request.scope.get(RELAY_FLAG):  # kommer over den private socket fra en nyere udgave, som har tjekket login
        return "hub"
    if request.scope.get("aihub_guest"):  # sat af gæstefilteret, som allerede har tjekket adgang og side
        return "guest"
    ts_user = _check_tailscale_sso(request)
    if ts_user:
        return ts_user
    proxy_user = _check_trusted_proxy(request.headers)
    if proxy_user:
        return proxy_user
    token = request.cookies.get(SESSION_COOKIE)
    user = validate_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Ikke logget ind")
    _used(token, request.headers.get("user-agent", ""))
    return user


def get_ws_user(websocket: WebSocket) -> str | None:
    ts_user = _check_tailscale_sso(websocket)
    if ts_user:
        return ts_user
    proxy_user = _check_trusted_proxy(websocket.headers)
    if proxy_user:
        return proxy_user
    token = websocket.cookies.get(SESSION_COOKIE)
    return validate_token(token)


async def relay_localhost_oauth_callback(callback_url: str) -> dict[str, Any]:
    """Leverer en localhost/127.0.0.1 OAuth-callback-URL til en CLI der lytter lokalt i containeren."""
    parsed = urlparse(callback_url.strip())
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(status_code=400, detail="URL skal starte med http:// eller https://")
    if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise HTTPException(status_code=400, detail="Kun localhost / 127.0.0.1 callback-URL'er er tilladt")
    if not parsed.port or parsed.port < 1024 or parsed.port > 65535:
        raise HTTPException(status_code=400, detail="Ugyldig port i callback-URL")
    if parsed.port == int(os.environ.get("AI_HUB_PORT") or 8560):  # hubben selv er ikke et login, der venter
        raise HTTPException(status_code=400, detail="Det er hubbens egen adresse. Kopiér adressen fra den side, loginnet sluttede på.")

    target = f"http://127.0.0.1:{parsed.port}{parsed.path or '/'}"
    if parsed.query:
        target += f"?{parsed.query}"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:  # følger ikke videre: svaret er modtaget, og en viderestilling kan pege hvor som helst hen
            resp = await client.get(target)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Kunne ikke nå lokal OAuth-lytter på port {parsed.port} (er login-sessionen stadig åben?): {exc}",
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=400, detail="Adressen blev afvist. Start loginnet forfra, og kopiér hele den nye adresse.")
    return {"ok": True, "status_code": resp.status_code, "body_preview": resp.text[:400]}
