"""Tailscale indbygget i hubben: forbind, hold forbindelsen i gang, og vælg hvem der logges ind automatisk.

tailscaled kører som hubbens egen baggrundsproces uden særlige rettigheder. Enhedens identitet ligger i
DATA_DIR/.tailscale_state, så adressen er den samme efter en opdatering. Kører der allerede en tailscaled i
containeren (f.eks. Unraids egen Tailscale-funktion), bruger hubben den og rører den ikke.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import auth, filer, handover, secret_env

DATA_DIR = auth.DATA_DIR
SOCKET = auth.TAILSCALED_SOCKET
STATE_DIR = DATA_DIR / ".tailscale_state"
LOG_FILE = DATA_DIR / "logs" / "tailscaled.log"
TARGET = f"http://127.0.0.1:{os.environ.get('AI_HUB_PORT', '8560')}"
_LOGIN_LINK = re.compile(r"https?://\S+/(?:a|register|f)/\S+")

router = APIRouter()
_lock = threading.RLock()  # én ændring ad gangen
_wake = threading.Event()
_child: subprocess.Popen[bytes] | None = None  # kun når denne udgave selv har startet den
PID_FILE = Path(handover.RUN_DIR) / "tailscaled.pid"  # en ny udgave af hubben overtager den, der kører
_stopping = False
_error = ""
_serve_link = ""


def _bin(name: str) -> str | None:
    # tailscaled ligger i /usr/sbin, som ikke er i hubbens PATH.
    return next((p for p in (f"/usr/bin/{name}", f"/usr/sbin/{name}", f"/usr/local/bin/{name}") if os.access(p, os.X_OK)), None) or shutil.which(name)


def _alive() -> bool:
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            s.connect(SOCKET)
        return True
    except OSError:
        return False


def _ts(*args: str, timeout: float = 15) -> tuple[int, str]:
    try:
        done = subprocess.run([_bin("tailscale") or "tailscale", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout)
        return done.returncode, done.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as exc:
        return 124, (exc.stdout or b"").decode("utf-8", "replace")
    except OSError as exc:
        return 127, str(exc)


def _status() -> dict[str, Any]:
    code, out = _ts("status", "--json", "--peers=false", timeout=8)
    try:
        return json.loads(out) if code == 0 else {}
    except ValueError:
        return {}


def _save(**changes: Any) -> None:
    cfg = {**auth.tailscale_config(), **changes}
    filer.write(auth.TAILSCALE_FILE, cfg)


def _enabled() -> bool:
    on = auth.tailscale_config().get("enabled")
    return bool(secret_env.get("TS_AUTHKEY") or (STATE_DIR / "tailscaled.state").exists()) if on is None else bool(on)


# --- Baggrundsprocessen ---

def _own_state() -> None:
    """Mappen kan være lavet af root, da Tailscale før blev startet uden for hubben."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    uid = os.getuid()
    if uid and (STATE_DIR.stat().st_uid != uid or any(p.lstat().st_uid != uid for p in STATE_DIR.rglob("*"))):
        subprocess.run(["sudo", "-n", "chown", "-R", f"{uid}:{os.getgid()}", str(STATE_DIR)], check=True, capture_output=True, timeout=20)


def _pid() -> int:
    """Den tailscaled, hubben selv har startet, også hvis det var en tidligere udgave. 0 = ingen."""
    try:
        pid = int(PID_FILE.read_text())
        parts = Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)
        return pid if parts[0].endswith("(tailscaled") and parts[1].split()[0] != "Z" else 0
    except (OSError, ValueError, IndexError):
        return 0


def _start_daemon() -> None:
    global _error, _child
    daemon = _bin("tailscaled")
    if not daemon:
        raise RuntimeError("Denne udgave af hubben har ikke Tailscale med. Opdatér hubben.")
    try:
        _own_state()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Hubben må ikke skrive i {STATE_DIR}") from exc
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("ab") as log:
        proc = _child = subprocess.Popen([daemon, f"-statedir={STATE_DIR}", f"-socket={SOCKET}", "-tun=userspace-networking"],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(40):
        if _alive():
            PID_FILE.parent.mkdir(parents=True, exist_ok=True)
            PID_FILE.write_text(str(proc.pid))
            _error = ""
            return
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    raise RuntimeError("Tailscale startede ikke. Se logs/tailscaled.log i hubbens datamappe.")


def _stop_daemon() -> None:
    global _child
    pid = _pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(40):
            if not _pid():
                break
            time.sleep(0.1)
        else:
            os.kill(pid, signal.SIGKILL)
    PID_FILE.unlink(missing_ok=True)
    if _child:
        _child.wait(5)
        _child = None


def _external() -> bool:
    return not _pid() and _alive()


def _plain(out: str) -> str:
    if "timeout waiting for Tailscale" in out:
        return "Tailscale svarede ikke i tide. Hubben prøver selv igen."
    return out.strip()[-300:]


def _publish() -> None:
    """Den sikre adresse (https) på enhedens Tailscale-navn, som peger på hubben."""
    global _serve_link, _error
    code, out = _ts("serve", "status", "--json")
    if code == 0 and TARGET in out:
        _serve_link = ""
        return
    code, out = _ts("serve", "--bg", TARGET, timeout=12)
    link = _LOGIN_LINK.search(out)
    _serve_link = link.group(0) if code and link else ""
    if code and not link:
        _error = _plain(out) or "Den sikre adresse kunne ikke slås til"


def _up(extra: list[str] | None = None) -> tuple[int, str]:
    name = os.environ.get("TS_HOSTNAME") or os.environ.get("TAILSCALE_HOSTNAME") or "ai-cli-hub"
    return _ts("up", "--reset", "--accept-dns=false", f"--hostname={name}", "--timeout=6s", *os.environ.get("TS_EXTRA_ARGS", "").split(), *(extra or []), timeout=20)


def _up_with_key(key: str) -> tuple[int, str]:
    # Nøglen gives som fil, så den ikke kan ses i proceslisten.
    with tempfile.NamedTemporaryFile("w", dir=DATA_DIR, prefix=".ts-") as f:
        f.write(key)
        f.flush()
        return _up([f"--auth-key=file:{f.name}"])


def _check() -> float:
    """Ét eftersyn. Svarer, hvor mange sekunder der går til det næste."""
    global _error
    with _lock:
        if _stopping or not handover.is_active():
            return 5 if not _stopping else 60
        if not _alive():
            if not _enabled():
                return 300
            _start_daemon()
        st = _status()
        state = st.get("BackendState")
        if state == "Running":
            me = st.get("Self") or {}
            owner = ((st.get("User") or {}).get(str(me.get("UserID"))) or {}).get("LoginName") or ""
            if owner != auth.tailscale_config().get("owner") and not me.get("Tags"):
                # Automatisk login er et valg. Skrives det ikke, så gælder reglen for en hub fra før 4.41 (auth.tailscale_sso_on).
                cfg = auth.tailscale_config()
                _save(owner=owner, **({} if "sso" in cfg or cfg.get("owner") else {"sso": False}))
            if not _external():
                _publish()
            return 15 if _serve_link else 60
        key = secret_env.get("TS_AUTHKEY").strip()
        if key and state == "NeedsLogin" and not _external():
            code, out = _up_with_key(key)
            if code:
                _error = _plain(out)
            return 60 if code else 1
        return 3  # venter på godkendelse


def _keep() -> None:
    global _error
    pause = 5.0
    while True:
        try:
            wait, pause = _check(), 5.0
        except Exception as exc:  # må aldrig stoppe eftersynet
            _error, wait, pause = str(exc)[-300:], pause, min(pause * 2, 300)
        _wake.wait(wait)
        _wake.clear()


def start() -> None:
    """Kaldes ved opstart. Hubben venter aldrig på Tailscale."""
    if os.environ.get("AI_HUB_PROEVERUM"):  # en prøvehub rører aldrig den rigtige Tailscale
        return
    threading.Thread(target=_keep, daemon=True, name="tailscale").start()


def stop() -> None:
    global _stopping
    _stopping = True
    if not os.environ.get("AI_HUB_PROEVERUM"):
        _stop_daemon()


# --- Siden ---

class SettingsBody(BaseModel):
    sso: bool = True
    allow: list[str] = []


class DisconnectBody(BaseModel):
    logout: bool = False


def overview() -> dict[str, Any]:
    alive = _alive()
    st = _status() if alive else {}
    me = st.get("Self") or {}
    state = st.get("BackendState") or ""
    name = (me.get("DNSName") or "").rstrip(".")
    running = state == "Running"
    cfg = auth.tailscale_config()
    return {
        "installed": bool(_bin("tailscale")), "enabled": alive or _enabled(), "external": _external(), "state": state,
        "login_url": st.get("AuthURL") or "" if not running else "", "serve_url": _serve_link if running else "",
        "url": f"https://{name}" if running and name and not _serve_link else "", "hostname": me.get("HostName") or "",
        "ips": me.get("TailscaleIPs") or [] if running else [], "owner": cfg.get("owner") or "",
        "sso": auth.tailscale_sso_on(), "sso_locked": auth.TAILSCALE_SSO_ENV is not None,
        "allow": cfg.get("allow") or [], "allow_fixed": sorted(auth.TAILSCALE_ALLOW_USERS), "error": _error,
    }


@router.get("/api/tailscale/status")
def api_status(_user: str = Depends(auth.get_current_user)) -> dict[str, Any]:
    return overview()


@router.post("/api/tailscale/connect")
def api_connect(_user: str = Depends(auth.get_current_user)) -> dict[str, Any]:
    global _error
    with _lock:
        _error = ""
        if _external():
            raise HTTPException(409, "Tailscale styres uden for hubben (f.eks. af Unraid)")
        _save(enabled=True)
        try:
            if not _alive():
                _start_daemon()
        except RuntimeError as exc:
            raise HTTPException(502, str(exc))
        for _ in range(20):  # en kendt enhed kommer selv på igen
            state = _status().get("BackendState")
            if state in ("Running", "NeedsLogin", "Stopped", "NeedsMachineAuth"):
                break
            time.sleep(0.3)
        if state != "Running":
            code, out = _up()
            if code and not _status().get("AuthURL"):
                _error = _plain(out)
    _wake.set()
    return overview()


@router.post("/api/tailscale/disconnect")
def api_disconnect(body: DisconnectBody, _user: str = Depends(auth.get_current_user)) -> dict[str, Any]:
    global _error, _serve_link
    with _lock:
        if _external():
            raise HTTPException(409, "Tailscale styres uden for hubben (f.eks. af Unraid)")
        code, out = _ts(*(("logout",) if body.logout else ("down",)))
        stays = body.logout and code != 0
        _save(enabled=False, **({"owner": ""} if body.logout and not stays else {}))
        _stop_daemon()
        _error = _serve_link = ""
    if stays:
        raise HTTPException(502, f"Forbindelsen er slået fra, men enheden kunne ikke logges ud af Tailscale. Fjern den på Tailscales egen side, eller forbind igen, og prøv én gang til. {_plain(out)}")
    return overview()


@router.post("/api/tailscale/settings")
def api_settings(body: SettingsBody, _user: str = Depends(auth.get_current_user)) -> dict[str, Any]:
    allow = list(dict.fromkeys(a.strip().lower() for a in body.allow if a.strip()))
    if any(not re.fullmatch(r"[^\s@,]+@[^\s@,]+", a) for a in allow):
        raise HTTPException(400, "Skriv hver person som i Tailscale, f.eks. navn@eksempel.dk")
    with _lock:
        _save(sso=body.sso, allow=allow)
    return overview()
