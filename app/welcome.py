"""Velkomsten første gang, og de logins til agenterne, som siden viser uden en terminal."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import accounts
from app.auth import get_current_user
from app.chat_manager import CHATS_DIR, provider_connected, rebuild_catalog
from app.cli_manager import HOME, _find_bin, get_accounts_status
from app.session_manager import PREFIX, create_session, kill_session, list_sessions
from app.usage_manager import forget as forget_usage

FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "welcome.json"
# En ny hub har ikke programmerne endnu. De hentes hos dem, der laver dem, første gang man logger ind.
INSTALL = {
    "claude": "curl -fsSL https://claude.ai/install.sh | bash",
    "codex": 'npm install -g --prefix "$HOME/.local" @openai/codex',
    "agy": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
    "grok": "curl -fsSL https://grok.com/product/build/install.sh | bash",
}
ENDED = "[Session afsluttet"  # skrives af session_manager, når programmet er færdigt
MAX_AGE = 900
_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)  # ét "find eller opret" ad gangen pr. konto
_done = False

router = APIRouter()


def _save(state: str, step: str = "") -> None:
    global _done
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "step": step}), encoding="utf-8")
    tmp.replace(FILE)
    _done = state == "done"


def status() -> dict[str, Any]:
    """Velkomsten vises kun på en helt ny hub. Er der en konto eller en samtale, bliver den aldrig vist."""
    if _done:
        return {"welcome": False, "welcome_step": ""}
    try:
        saved = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not saved and (any(map(provider_connected, [*(a["id"] for a in accounts.everyone()), "ollama"])) or any(CHATS_DIR.glob("*.json"))):
        saved = {"state": "done"}
        _save("done")
    return {"welcome": saved.get("state") != "done", "welcome_step": saved.get("step", "")}


class WelcomeBody(BaseModel):
    state: Literal["open", "done"]
    step: str = Field("", max_length=20)


@router.put("/api/welcome")
def api_welcome(body: WelcomeBody, _user: str = Depends(get_current_user)):
    if not _done:  # en anden enhed kan allerede være færdig
        _save(body.state, body.step)
    return {"ok": True}


# --- Login til en agent ---

class CodeBody(BaseModel):
    code: str = Field(max_length=6000)


def _account(account_id: str) -> dict[str, Any]:
    acc = next((a for a in get_accounts_status(github=account_id == "gh") if a["id"] == account_id and not accounts.gone(account_id)), None)
    if not acc:
        raise HTTPException(status_code=404, detail="Ukendt konto")
    return acc


def _screen(sid: str) -> str:
    # -J samler en adresse, der er brudt over flere linjer
    out = subprocess.run(["tmux", "capture-pane", "-J", "-p", "-S", "-200", "-t", f"={PREFIX}{sid}:"], capture_output=True, text=True)
    return out.stdout


def _session(acc: dict[str, Any], sid: str) -> dict[str, Any]:
    found = next((s for s in list_sessions() if s["id"] == sid and s["kind"] == "login" and s["account"] == acc["id"]), None)
    if not found:
        raise HTTPException(status_code=404, detail="Loginnet er lukket. Prøv igen.")
    return found


class LoginBody(BaseModel):
    restart: bool = False  # "Prøv igen": det login, der gik i stå, skal ikke bruges igen


@router.post("/api/accounts/{account_id}/login")
def api_account_login(account_id: str, body: LoginBody | None = None, _user: str = Depends(get_current_user)):
    acc = _account(account_id)
    with _locks[acc["id"]]:
        session = None
        # Et login, der allerede venter, bruges igen, så en kode fra den side, man lige har åbnet, stadig passer.
        for old in [s for s in list_sessions() if s["kind"] == "login" and s["account"] == acc["id"]]:
            if session is None and not (body and body.restart) and time.time() - old["created_at"] < MAX_AGE and ENDED not in _screen(old["id"]):
                session = old
            else:
                kill_session(old["id"])
        if session is None:
            command = acc["login_cmd"]
            if acc["cli"] in INSTALL and not _find_bin(acc["cli"]):
                command = f"echo {shlex.quote('Henter programmet …')}; {INSTALL[acc['cli']]} && hash -r && {{ {command}; }}"
            session = create_session(preset="bash", cwd=str(HOME), title=f"Login · {acc['name']}", custom_cmd=command,
                                     kind="login", account=acc["id"])
    return {"session": session}


@router.get("/api/accounts/{account_id}/login/{sid}")
def api_login_state(account_id: str, sid: str, _user: str = Depends(get_current_user)):
    acc = _account(account_id)
    session = _session(acc, sid)
    text = _screen(sid)
    ended = ENDED in text
    links = re.findall(r"https://[^\s\"'<>]+", text)
    # Installationen skriver også adresser. Kun en login-adresse har et langt spørgsmål bagpå.
    link = next((u for u in reversed(links) if "?" in u and len(u) > 60), "")
    ready = bool(acc["logged_in"] and (acc["updated_at"] or 0) >= session["created_at"])
    if ready:  # så står kontoen på listerne, når siden henter dem om lidt
        accounts.remember()
        forget_usage()
        rebuild_catalog()
    return {
        "link": link,
        "ready": ready,
        "ended": ended,
        "installing": not link and not ended and "Henter programmet" in text,
    }


@router.post("/api/accounts/{account_id}/login/{sid}")
def api_login_code(account_id: str, sid: str, body: CodeBody, _user: str = Depends(get_current_user)):
    _session(_account(account_id), sid)
    code = "".join(body.code.split())
    if not code or not code.isprintable():
        raise HTTPException(status_code=400, detail="Indsæt koden først.")
    if ENDED in _screen(sid):  # her venter en kommandolinje og ikke et login
        raise HTTPException(status_code=409, detail="Loginnet er lukket. Prøv igen.")
    target = f"={PREFIX}{sid}:"
    for keys in (["-l", "--", code], ["Enter"]):
        if subprocess.run(["tmux", "send-keys", "-t", target, *keys], capture_output=True).returncode:
            raise HTTPException(status_code=409, detail="Loginnet er lukket. Prøv igen.")
    return {"ok": True}


class ApiKeyBody(BaseModel):
    api_key: str = Field(max_length=500)


@router.post("/api/accounts/{account_id}/api-key")
def api_account_api_key(account_id: str, body: ApiKeyBody, _user: str = Depends(get_current_user)):
    acc = _account(account_id)
    if acc["cli"] != "grok":
        raise HTTPException(status_code=400, detail="API-nøgle understøttes kun til Grok.")
    try:
        accounts.save_grok_api_key(acc["id"], body.api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    accounts.remember()
    forget_usage()
    rebuild_catalog()
    return {"ok": True}
