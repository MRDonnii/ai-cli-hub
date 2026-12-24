from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import secrets
import socket
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException, Request, WebSocket
from fastapi.requests import HTTPConnection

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


def _load_auth() -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if AUTH_FILE.exists():
        try:
            return json.loads(AUTH_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    init_user = os.environ.get("AI_HUB_INIT_USER", "admin").strip() or "admin"
    init_pass = os.environ.get("AI_HUB_INIT_PASSWORD", "").strip()
    generated = False
    if not init_pass:
        init_pass = secrets.token_urlsafe(12)
        generated = True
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
    AUTH_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(AUTH_FILE, 0o600)
    if generated:
        print(f"[AI-CLI-Hub] Oprettet initial bruger '{init_user}' med adgangskode: {init_pass}", flush=True)
    return data


def _save_auth(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = AUTH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(AUTH_FILE)


def ensure_auth_initialized() -> None:
    _load_auth()


def verify_credentials(username: str, password: str) -> bool:
    data = _load_auth()
    if username.strip() != data["username"]:
        return False
    expected = data["password_hash"]
    actual = _pbkdf2_hash(password, data["salt"])
    return hmac.compare_digest(expected, actual)


def local_username() -> str:
    """Navnet til hubbens eget login. Det kan være et andet end den bruger, en proxy eller Tailscale melder ind."""
    return _load_auth()["username"]


def first_password() -> bool:
    return bool(_load_auth().get("first_password"))


def create_session(username: str) -> str:
    data = _load_auth()
    now = int(time.time())
    # Ryd udløbne sessioner
    sessions = {k: v for k, v in data.get("sessions", {}).items() if v.get("exp", 0) > now}
    token = secrets.token_urlsafe(32)
    sessions[token] = {"user": username, "iat": now, "exp": now + SESSION_TTL}
    data["sessions"] = sessions
    _save_auth(data)
    return token


def revoke_session(token: str | None) -> None:
    if not token:
        return
    data = _load_auth()
    if token in data.get("sessions", {}):
        del data["sessions"][token]
        _save_auth(data)


def change_password(current_password: str, new_password: str | None = None, new_username: str | None = None) -> None:
    data = _load_auth()
    if not hmac.compare_digest(data["password_hash"], _pbkdf2_hash(current_password, data["salt"])):
        raise HTTPException(status_code=400, detail="Nuværende adgangskode er forkert")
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
    _save_auth(data)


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
    if not token:
        return None
    data = _load_auth()
    sess = data.get("sessions", {}).get(token)
    if not sess:
        return None
    if sess.get("exp", 0) < int(time.time()):
        return None
    return sess.get("user")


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
    """Tailscale-login bruger ingen cookie. En fremmed hjemmeside i browseren må derfor ikke kunne sende kald med det."""
    origin = headers.get("origin")
    if not origin:
        return True
    host = urlparse(origin).netloc.lower()
    return bool(host) and host in {(headers.get(name) or "").lower() for name in ("host", "x-forwarded-host")}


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

    target = f"http://127.0.0.1:{parsed.port}{parsed.path or '/'}"
    if parsed.query:
        target += f"?{parsed.query}"

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(target)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Kunne ikke nå lokal OAuth-lytter på port {parsed.port} (er login-sessionen stadig åben?): {exc}",
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=400, detail="Adressen blev afvist. Start loginnet forfra, og kopiér hele den nye adresse.")
    return {"ok": True, "status_code": resp.status_code, "body_preview": resp.text[:400]}
