"""Et projekt, der laves i hubben, oprettes også i Claude-appen og i Codex (ChatGPT)."""
from __future__ import annotations

import json
import logging
import os
import re
import select
import shutil
import subprocess
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from app import accounts, rc_manager
from app.rc_manager import HOME

log = logging.getLogger(__name__)
PROJECTS_DIR = HOME / "projects"


def clean_name(name: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in name).split())[:80]


def folder_for(name: str) -> Path:
    """Projektets egen mappe. Navnet må ikke kunne pege ud af projektmappen."""
    safe = clean_name(name).replace("/", "-").replace("\\", "-").strip(". ") or "Projekt"
    folder = PROJECTS_DIR / safe
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _slug(name: str) -> str:
    s = unicodedata.normalize("NFC", name).lower().replace("æ", "ae").replace("ø", "oe").replace("å", "aa")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40] or uuid.uuid4().hex[:8]


def _known(prefix: str, name: str, folder: str) -> str | None:
    from app.sources import source_projects

    for p in source_projects():
        if p["key"].startswith(prefix + ":") and (p["name"].casefold() == name.casefold() or p["roots"] == [folder]):
            return p["key"]
    return None


def _primary_claude() -> tuple[str, str]:
    """Finder aktiv primær Claude-konto via accounts.listed('claude')."""
    listed = accounts.listed("claude")
    acc = (
        next((a for a in listed if a.get("base") and accounts.logged_in(a["id"])), None)
        or next((a for a in listed if accounts.logged_in(a["id"])), None)
        or next((a for a in listed if a.get("base")), None)
        or (listed[0] if listed else None)
    )
    acc_id = str(acc["id"]) if acc else "claude-primary"
    rc_tag = acc_id.split("-", 1)[1] if "-" in acc_id else acc_id
    return acc_id, rc_tag


def _in_claude(name: str, folder: str) -> str | None:
    acc_id, rc_tag = _primary_claude()
    if not shutil.which("claude") or not accounts.logged_in(acc_id):
        return None
    if not folder.isprintable():  # stien skrives på én linje i en fil, som systemet læser
        raise ValueError("Mappens navn indeholder tegn, der ikke kan bruges")
    if key := _known("claude", name, folder):
        return key
    rc_manager.CLAUDE_RC_DIR.mkdir(parents=True, exist_ok=True)
    # Samme endelse som de andre projekter på kontoen, fx "Navn (Hjemme)".
    suffix = ""
    for f in sorted(rc_manager.CLAUDE_RC_DIR.glob(f"*-{rc_tag}.env")):
        if m := re.search(r"\([^()]*\)", rc_manager._parse_env_file(f).get("RC_NAME", "")):
            suffix = " " + m.group(0)
            break
    base = _slug(name)
    stem, n = f"{base}-{rc_tag}", 2
    while (rc_manager.CLAUDE_RC_DIR / f"{stem}.env").exists():
        stem, n = f"{base}-{n}-{rc_tag}", n + 1
    (rc_manager.CLAUDE_RC_DIR / f"{stem}.env").write_text(
        f"RC_ACCOUNT={rc_tag}\nRC_DIR={folder}\nRC_NAME={name}{suffix}\n", encoding="utf-8")
    service = f"claude-{stem}"
    rc_manager.set_rc_autostart(service, True)
    rc_manager.start_rc_service(service)
    _answer_trust(f"{rc_manager.RC_PREFIX}{service}", folder)
    return f"claude:{stem}"


def _answer_trust(session: str, folder: str) -> None:
    """Claude spørger, om man stoler på en ny mappe. Det har brugeren sagt ja til i projektvinduet, så svaret gives videre."""
    target = f"={session}:"
    screen = lambda: subprocess.run(["tmux", "capture-pane", "-p", "-J", "-t", target], capture_output=True, text=True).stdout  # noqa: E731
    keys = lambda k: subprocess.run(["tmux", "send-keys", "-t", target, k], capture_output=True)  # noqa: E731
    end = time.monotonic() + 40
    while time.monotonic() < end:
        text = screen()
        if "Trust this folder?" in text:
            if f"Folder: {folder}" not in text:
                return
            if re.search(r"❯\s*Yes, I trust", text):
                keys("Enter")
                return
            keys("Down")
        elif "Connected" in text:
            return
        time.sleep(0.5)


def _codex_call(codex_home: Path, method: str, params: dict[str, Any], timeout: float = 20) -> dict[str, Any]:
    env = {**os.environ, "CODEX_HOME": str(codex_home)}
    proc = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=env, cwd=str(HOME))
    try:
        def send(msg: dict[str, Any]) -> None:
            proc.stdin.write(json.dumps(msg).encode() + b"\n")
            proc.stdin.flush()

        buf, end = b"", time.monotonic() + timeout

        def answer(want: int) -> dict[str, Any]:
            nonlocal buf
            while True:
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = json.loads(line)
                    if msg.get("id") == want and ("result" in msg or "error" in msg):
                        if "error" in msg:
                            raise RuntimeError(str(msg["error"].get("message")))
                        return msg["result"]
                if not select.select([proc.stdout], [], [], max(0, end - time.monotonic()))[0]:
                    raise TimeoutError("Codex svarede ikke")
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    raise RuntimeError("Codex stoppede")
                buf += chunk

        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ai-cli-hub", "version": "1"},
                                                          "capabilities": {"experimentalApi": True}}})
        answer(1)
        send({"method": "initialized"})
        send({"id": 2, "method": method, "params": params})
        return answer(2)
    finally:
        proc.kill()
        proc.wait()


def _in_codex(name: str, folder: str) -> list[str]:
    keys = []
    if not shutil.which("codex"):
        return keys
    for acc in accounts.listed("codex"):
        home, tag = accounts.home(acc["id"]), accounts.codex_tag(acc["id"])
        if not accounts.logged_in(acc["id"]):
            continue
        try:
            key = _known(tag, name, folder)
            if not key:
                made = _codex_call(home, "project/create", {"idempotencyKey": str(uuid.uuid4()), "name": name, "roots": [{"path": folder}]})
                key = f"{tag}:{made['project']['id']}"
            keys.append(key)
        except Exception as exc:
            log.warning("Projektet kunne ikke oprettes i Codex: %s", exc)
    return keys


def create_in_apps(project: dict[str, Any]) -> list[str]:
    """Opretter projektet i de apps, der er logget ind på. En app, der fejler, må ikke stoppe de andre."""
    name, folder = clean_name(project["name"]), project["cwd"]
    keys = _in_codex(name, folder)
    try:
        if key := _in_claude(name, folder):
            keys.append(key)
    except Exception as exc:
        log.warning("Projektet kunne ikke oprettes i Claude: %s", exc)
    return keys
