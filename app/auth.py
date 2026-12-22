from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException, Request, WebSocket

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
AUTH_FILE = DATA_DIR / "auth.json"
SESSION_COOKIE = "ai_hub_session"
SESSION_TTL = 60 * 60 * 24 * 30  # 30 dage
TRUSTED_PROXY_HEADER = os.environ.get("AI_HUB_TRUSTED_PROXY_HEADER", "").strip()
TRUSTED_PROXY_SECRET = os.environ.get("AI_HUB_TRUSTED_PROXY_SECRET", "").strip()
TRUSTED_PROXY_SECRET_HEADER = os.environ.get("AI_HUB_TRUSTED_PROXY_SECRET_HEADER", "X-AI-Hub-Proxy-Secret").strip()
TAILSCALE_SSO_ENABLED = os.environ.get("AI_HUB_TAILSCALE_SSO", "true").strip().lower() in ("1", "true", "yes")
TAILSCALE_ALLOW_USERS = {
    u.strip().lower() for u in os.environ.get("AI_HUB_TAILSCALE_ALLOW", "").split(",") if u.strip()
}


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


# Headers som en proxy (Tailscale Serve, Caddy, Kontrolrum) sætter. Findes en af dem, er kaldet
# ikke et direkte lokalt kald fra containeren, selv om forbindelsen kommer fra 127.0.0.1.
_PROXY_MARKERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip", "tailscale-user-login")


def is_direct_local(headers: Any, client_host: str | None) -> bool:
    """True kun for processer inde i containeren, der kalder hubben direkte uden proxy."""
    if client_host not in ("127.0.0.1", "::1"):
        return False
    return not any(headers.get(name) for name in _PROXY_MARKERS)


def _check_tailscale_sso(headers: Any, client_host: str | None) -> str | None:
    if not TAILSCALE_SSO_ENABLED:
        return None
    # Tailscale Serve proxy'er lokalt fra 127.0.0.1 / ::1 — afvis altid spoofede headers udefra.
    # Kræver at uvicorn kører med --no-proxy-headers, ellers kan X-Forwarded-For forfalske client_host.
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        return None
    ts_login = (headers.get("Tailscale-User-Login") or headers.get("tailscale-user-login") or "").strip()
    if not ts_login:
        return None
    if TAILSCALE_ALLOW_USERS and ts_login.lower() not in TAILSCALE_ALLOW_USERS:
        return None
    ts_name = (headers.get("Tailscale-User-Name") or "").strip()
    return ts_name or ts_login.split("@")[0]


def get_current_user(request: Request) -> str:
    ts_user = _check_tailscale_sso(request.headers, request.client.host if request.client else None)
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
    ts_user = _check_tailscale_sso(websocket.headers, websocket.client.host if websocket.client else None)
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
        return {
            "ok": resp.status_code < 400,
            "status_code": resp.status_code,
            "body_preview": resp.text[:400],
        }
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Kunne ikke nå lokal OAuth-lytter på port {parsed.port} (er login-sessionen stadig åben?): {exc}",
        )
