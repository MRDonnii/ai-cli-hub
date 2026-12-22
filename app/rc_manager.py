from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
LOG_DIR = DATA_DIR / "logs"
STATE_FILE = DATA_DIR / "rc_state.json"
CLAUDE_RC_DIR = HOME / ".config" / "claude-rc"
RC_PREFIX = "rc-"

URL_RE = re.compile(r"https://[^\s\x1b\"'<>]+")


def _load_state() -> dict[str, dict[str, Any]]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_state(state: dict[str, dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _discover_services() -> list[dict[str, Any]]:
    services: list[dict[str, Any]] = []

    if CLAUDE_RC_DIR.exists():
        for env_file in sorted(CLAUDE_RC_DIR.glob("*.env")):
            env_data = _parse_env_file(env_file)
            rc_account = env_data.get("RC_ACCOUNT", "primary")
            rc_dir = env_data.get("RC_DIR", str(HOME / "projects"))
            raw_name = env_data.get("RC_NAME", env_file.stem)
            rc_name = f"{raw_name} · AI CLI Hub" if "AI CLI Hub" not in raw_name else raw_name
            sid = env_file.stem
            if rc_account == "secondary":
                cmd = (
                    "unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; "
                    "export CLAUDE_CONFIG_DIR=/home/aihub/.claude-secondary; "
                    f"cd {json.dumps(rc_dir)} && exec claude remote-control --name {json.dumps(rc_name)}"
                )
            else:
                cmd = (
                    "unset CLAUDE_CONFIG_DIR CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; "
                    f"cd {json.dumps(rc_dir)} && exec claude remote-control --name {json.dumps(rc_name)}"
                )
            services.append({
                "id": f"claude-{sid}",
                "kind": "claude-rc",
                "name": rc_name,
                "account": rc_account,
                "cwd": rc_dir,
                "cmd": cmd,
            })

    # Indbyggede Antigravity tjenester
    services.append({
        "id": "agy-remote-control",
        "kind": "agy-rc",
        "name": "Antigravity Remote Control · AI CLI Hub",
        "account": "google",
        "cwd": str(HOME / "projects"),
        "cmd": f"cd {json.dumps(str(HOME / 'projects'))} && exec agy remote-control start --name 'AI CLI Hub'",
    })
    services.append({
        "id": "agy-web-hub",
        "kind": "agy-hub",
        "name": "Antigravity Web Hub (port 4400)",
        "account": "google",
        "cwd": str(HOME / "projects"),
        "cmd": f"cd {json.dumps(str(HOME / 'projects'))} && exec agy --hub --hub-port 4400",
    })
    return services


def _tmux_running() -> set[str]:
    proc = subprocess.run(["tmux", "list-sessions", "-F", "#{session_name}"], capture_output=True, text=True)
    if proc.returncode != 0:
        return set()
    return set(proc.stdout.splitlines())


MAX_LOG_BYTES = 5_000_000
KEEP_LOG_BYTES = 1_000_000


def trim_logs() -> None:
    """Holder tjenesternes logs små. Remote Control tegner skærmen løbende og fylder ellers flere GB om måneden."""
    for path in LOG_DIR.glob("*.log"):
        try:
            if path.stat().st_size <= MAX_LOG_BYTES:
                continue
            with path.open("r+b") as f:
                f.seek(-KEEP_LOG_BYTES, os.SEEK_END)
                tail = f.read()
                f.seek(0)
                f.write(tail)
                f.truncate(len(tail))
        except OSError:
            continue


def _extract_last_url(log_path: Path) -> str | None:
    if not log_path.exists():
        return None
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")[-16000:]
        urls = URL_RE.findall(text)
        return urls[-1] if urls else None
    except Exception:
        return None


def _agy_rc_status() -> tuple[bool, str | None]:
    proc = subprocess.run(["agy", "remote-control", "status"], capture_output=True, text=True, timeout=6)
    out = (proc.stdout or proc.stderr or "").strip()
    up = proc.returncode == 0 and ("running" in out.lower() or "connected" in out.lower() or "active" in out.lower())
    return up, ("https://antigravity.google.com" if up else None)


def list_rc_services() -> list[dict[str, Any]]:
    running = _tmux_running()
    state = _load_state()
    result: list[dict[str, Any]] = []
    for svc in _discover_services():
        sid = svc["id"]
        tmux_name = f"{RC_PREFIX}{sid}"
        log_path = LOG_DIR / f"{sid}.log"
        st = state.get(sid, {})
        if sid == "agy-remote-control":
            is_up, remote_url = _agy_rc_status()
        else:
            is_up = tmux_name in running
            remote_url = _extract_last_url(log_path) if is_up else None
        result.append({
            "id": sid,
            "kind": svc["kind"],
            "name": svc["name"],
            "account": svc["account"],
            "cwd": svc["cwd"],
            "running": is_up,
            "autostart": bool(st.get("autostart", False)),
            "remote_url": remote_url,
            "started_at": st.get("started_at") if is_up else None,
        })
    return result


def start_rc_service(service_id: str) -> dict[str, Any]:
    services = {s["id"]: s for s in _discover_services()}
    svc = services.get(service_id)
    if not svc:
        raise ValueError(f"Ukendt tjeneste: {service_id}")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{service_id}.log"
    tmux_name = f"{RC_PREFIX}{service_id}"

    # Stop eksisterende hvis den allerede kører
    subprocess.run(["tmux", "kill-session", "-t", tmux_name], capture_output=True)

    cwd = Path(svc["cwd"])
    if not cwd.exists():
        cwd = HOME

    wrapped = f"bash -lc {json.dumps(svc['cmd'])}"
    proc = subprocess.run(
        ["tmux", "new-session", "-d", "-s", tmux_name, "-c", str(cwd), wrapped],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Kunne ikke starte {service_id}: {proc.stderr.strip()}")

    # Log output via pipe-pane så brugeren kan se logs & fange remote-URL'er
    subprocess.run(
        ["tmux", "pipe-pane", "-t", tmux_name, "-o", f"cat >> {json.dumps(str(log_path))}"],
        capture_output=True,
    )

    state = _load_state()
    entry = state.get(service_id, {})
    entry["started_at"] = int(time.time())
    state[service_id] = entry
    _save_state(state)
    return {"id": service_id, "running": True}


def stop_rc_service(service_id: str) -> dict[str, Any]:
    if service_id == "agy-remote-control":
        subprocess.run(["agy", "remote-control", "stop"], capture_output=True)
    tmux_name = f"{RC_PREFIX}{service_id}"
    subprocess.run(["tmux", "kill-session", "-t", tmux_name], capture_output=True)
    return {"id": service_id, "running": False}


def set_rc_autostart(service_id: str, enabled: bool) -> dict[str, Any]:
    state = _load_state()
    entry = state.get(service_id, {})
    entry["autostart"] = bool(enabled)
    state[service_id] = entry
    _save_state(state)
    return {"id": service_id, "autostart": bool(enabled)}


def get_rc_logs(service_id: str, max_bytes: int = 24000) -> str:
    log_path = LOG_DIR / f"{service_id}.log"
    if not log_path.exists():
        return "(Ingen log endnu)"
    data = log_path.read_bytes()
    if len(data) > max_bytes:
        data = data[-max_bytes:]
    return data.decode("utf-8", errors="replace")


def boot_autostart_services() -> None:
    state = _load_state()
    running = _tmux_running()
    for sid, st in state.items():
        if st.get("autostart") and f"{RC_PREFIX}{sid}" not in running:
            try:
                start_rc_service(sid)
            except Exception as exc:
                print(f"[AI-CLI-Hub] Autostart fejlede for {sid}: {exc}", flush=True)
