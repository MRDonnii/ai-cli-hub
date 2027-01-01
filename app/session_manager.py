from __future__ import annotations

import contextlib
import os
import re
import secrets
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from app import account_names, accounts, filer, ram_guard, spar

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
META_FILE = DATA_DIR / "sessions.json"
PREFIX = "aihub-"
_META = threading.Lock()  # oplysningerne læses, ændres og skrives af flere tråde

BASH = {"label": "Bash Shell", "cmd": "exec bash -l", "color": "#94a3b8"}


def _preset(account_id: str) -> dict[str, str]:
    fam = accounts.family(account_id)
    label = {"claude": "Claude", "codex": "Codex (GPT)", "agy": "Antigravity (agy)", "grok": "Grok (xAI)"}[fam]
    return {"label": account_names.full(label, account_id), "cmd": accounts.shell(account_id, fam), "color": accounts.color(account_id)}


def presets() -> dict[str, dict[str, str]]:
    """Listen over programmer med de navne, brugeren selv har givet sine konti."""
    return {**{a["id"]: _preset(a["id"]) for a in accounts.everyone() if accounts.active(a)}, "bash": BASH}


def preset_of(preset_id: str) -> dict[str, str]:
    """Også for en terminal, hvis konto er fjernet siden."""
    return _preset(preset_id) if accounts.get(preset_id) else BASH


def _load_meta() -> dict[str, dict[str, Any]]:
    return filer.peek(META_FILE, {})


def _save_meta(meta: dict[str, dict[str, Any]]) -> None:
    with contextlib.suppress(filer.FilFejl):  # terminalen virker også uden sit navn. Siden fortæller, at filen er ødelagt
        filer.write(META_FILE, meta)


def _tmux_list_raw() -> dict[str, dict[str, Any]] | None:
    """None, når tmux ikke kunne svare. Det er ikke det samme som, at der ingen terminaler er."""
    proc = subprocess.run(
        ["tmux", "list-sessions", "-F", "#{session_name}\t#{session_created}\t#{session_attached}\t#{pane_current_path}"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {} if re.search(r"no server running|No such file|no sessions", proc.stderr) else None
    result: dict[str, dict[str, Any]] = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 4 and parts[0].startswith(PREFIX):
            sid = parts[0][len(PREFIX):]
            result[sid] = {
                "tmux_name": parts[0],
                "created_at": int(parts[1]) if parts[1].isdigit() else int(time.time()),
                "attached": parts[2] != "0",
                "cwd": parts[3],
            }
    return result


def list_sessions() -> list[dict[str, Any]]:
    with _META:
        active = _tmux_list_raw()
        if active is None:  # navnene på terminalerne må ikke blive slettet, fordi tmux fejler et øjeblik
            return []
        meta = _load_meta()
        # Ryd døde sessioner fra metadata
        cleaned = {k: v for k, v in meta.items() if k in active}
        if len(cleaned) != len(meta):
            _save_meta(cleaned)

    sessions: list[dict[str, Any]] = []
    for sid, info in active.items():
        m = cleaned.get(sid, {})
        preset_id = m.get("preset", "bash")
        preset = preset_of(preset_id)
        sessions.append({
            "id": sid,
            "tmux_name": info["tmux_name"],
            "title": m.get("title") or f"{preset['label']} · {Path(info['cwd']).name}",
            "preset": preset_id,
            "preset_label": preset["label"],
            "color": preset["color"],
            "cwd": info["cwd"],
            "created_at": m.get("created_at", info["created_at"]),
            "attached": info["attached"],
            "kind": m.get("kind", "workspace"),
            "account": m.get("account"),
        })
    sessions.sort(key=lambda x: x["created_at"], reverse=True)
    return sessions


def create_session(
    preset: str = "claude-primary",
    cwd: str | None = None,
    title: str | None = None,
    custom_cmd: str | None = None,
    kind: str = "workspace",
    account: str | None = None,
) -> dict[str, Any]:
    target_dir = Path(cwd or str(HOME / "projects")).expanduser()
    if not target_dir.exists() or not target_dir.is_dir():
        target_dir = HOME

    sid = secrets.token_hex(4)
    tmux_name = f"{PREFIX}{sid}"
    preset_info = preset_of(preset)
    shell_cmd = custom_cmd if custom_cmd else preset_info["cmd"]
    if not custom_cmd and accounts.get(preset):  # kun selve agenten får mærket, ikke det, brugeren selv skriver bagefter
        shell_cmd = spar.export(preset) + accounts.shell(preset, f"{ram_guard.MARK}=1 {accounts.family(preset)}")
    # Hold shell åben hvis CLI afslutter, så brugeren ser evt. fejl/resultat
    wrapped = "bash -lc " + shlex.quote(f'{shell_cmd}\necho; echo "[Session afsluttet — tryk Enter for shell eller luk fanen]"; exec bash -l')

    proc = subprocess.run(
        ["tmux", "new-session", "-d", "-s", tmux_name, "-c", str(target_dir), wrapped],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Kunne ikke starte tmux-session: {proc.stderr.strip()}")

    # Sæt pæn tmux-opsætning (mus + stor scrollback + ingen status-støj i xterm)
    subprocess.run(["tmux", "set-option", "-t", f"={tmux_name}:", "status", "off"], capture_output=True)
    subprocess.run(["tmux", "set-option", "-t", f"={tmux_name}:", "history-limit", "20000"], capture_output=True)
    subprocess.run(["tmux", "set-option", "-t", f"={tmux_name}:", "mouse", "on"], capture_output=True)

    final_title = (title or "").strip() or f"{preset_info['label']} · {target_dir.name}"
    info = {"title": final_title, "preset": preset, "cwd": str(target_dir), "created_at": int(time.time()), "kind": kind}
    if account:
        info["account"] = account
    with _META:
        _save_meta({**_load_meta(), sid: info})
    return {
        "id": sid,
        "tmux_name": tmux_name,
        "title": final_title,
        "preset": preset,
        "preset_label": preset_info["label"],
        "color": preset_info["color"],
        "cwd": str(target_dir),
        "created_at": info["created_at"],
        "attached": False,
        "kind": kind,
    }


def kill_session(sid: str) -> bool:
    if not re.fullmatch(r"[a-f0-9]{4,16}", sid):
        return False
    tmux_name = f"{PREFIX}{sid}"
    subprocess.run(["tmux", "kill-session", "-t", f"={tmux_name}"], capture_output=True)
    with _META:
        meta = _load_meta()
        if meta.pop(sid, None) is not None:
            _save_meta(meta)
    return True


def session_exists(sid: str) -> bool:
    if not re.fullmatch(r"[a-f0-9]{4,16}", sid):
        return False
    proc = subprocess.run(["tmux", "has-session", "-t", f"={PREFIX}{sid}"], capture_output=True)
    return proc.returncode == 0


def list_projects() -> list[dict[str, Any]]:
    roots = [
        ("Projekter", HOME / "projects"),
        ("Work", HOME / "work"),
        ("Codex", HOME / "Codex"),
        ("AI-Workspace", Path("/mnt/ai-workspace")),
    ]
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for group, root in roots:
        if not root.exists() or not root.is_dir():
            continue
        # Tilføj selve roden først
        rstr = str(root)
        if rstr not in seen:
            seen.add(rstr)
            items.append({
                "name": f"{group} (rod)",
                "path": rstr,
                "group": group,
                "is_git": (root / ".git").exists(),
            })
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
        except PermissionError:
            continue
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith(".") or entry.name in ("__pycache__", "node_modules"):
                continue
            pstr = str(entry)
            if pstr in seen:
                continue
            seen.add(pstr)
            items.append({
                "name": entry.name,
                "path": pstr,
                "group": group,
                "is_git": (entry / ".git").exists(),
            })
    return items
