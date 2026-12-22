from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
LOG_DIR = DATA_DIR / "logs"
STATE_FILE = DATA_DIR / "rc_state.json"
CLAUDE_RC_DIR = HOME / ".config" / "claude-rc"
RC_PREFIX = "rc-"
STOP_GRACE_S = 10.0
RETRY_S = 30

_lock = threading.RLock()
_shutdown = threading.Event()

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
            unset = "CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN"
            if rc_account == "secondary":
                account_env = f"unset {unset}; export CLAUDE_CONFIG_DIR={shlex.quote(str(HOME / '.claude-secondary'))}; "
            else:
                account_env = f"unset CLAUDE_CONFIG_DIR {unset}; "
            cmd = (
                f"{account_env}cd {shlex.quote(rc_dir)} && exec claude remote-control"
                f" --name {shlex.quote(rc_name)} --remote-control-session-name-prefix {shlex.quote(raw_name)}"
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
        "cmd": f"cd {shlex.quote(str(HOME / 'projects'))} && exec agy remote-control start --name 'AI CLI Hub'",
    })
    services.append({
        "id": "agy-web-hub",
        "kind": "agy-hub",
        "name": "Antigravity Web Hub (port 4400)",
        "account": "google",
        "cwd": str(HOME / "projects"),
        "cmd": f"cd {shlex.quote(str(HOME / 'projects'))} && exec agy --hub --hub-port 4400",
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
    if not shutil.which("agy"):
        return False, None
    try:
        proc = subprocess.run(["agy", "remote-control", "status"], capture_output=True, text=True, timeout=6)
    except (OSError, subprocess.TimeoutExpired):
        return False, None
    out = (proc.stdout or proc.stderr or "").strip()
    up = proc.returncode == 0 and ("running" in out.lower() or "connected" in out.lower() or "active" in out.lower())
    return up, ("https://antigravity.google.com" if up else None)


def _is_installed(svc: dict[str, Any]) -> bool:
    return bool(shutil.which("claude" if svc["kind"] == "claude-rc" else "agy"))


def _agent_pids(tmux_name: str) -> list[int]:
    """Selve agentens processer i tmux-sessionen, ikke skallen omkring dem."""
    out = subprocess.run(["tmux", "list-panes", "-s", "-t", f"={tmux_name}:", "-F", "#{pane_pid}"], capture_output=True, text=True)
    todo = [int(p) for p in out.stdout.split()]
    children: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            children.setdefault(int(stat.read_text().rsplit(")", 1)[1].split()[1]), []).append(int(stat.parent.name))
        except (OSError, IndexError, ValueError):
            continue
    found: list[int] = []
    while todo:
        pid = todo.pop()
        try:
            argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"remote-control" in argv or b"--hub" in argv:
            found.append(pid)
        else:
            todo.extend(children.get(pid, []))
    return found


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def _stop_session(tmux_name: str) -> None:
    """Beder agenten lukke selv, så Claude når at frigive mappen, og lukker først derefter tmux."""
    pids = _agent_pids(tmux_name)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.monotonic() + STOP_GRACE_S
    while time.monotonic() < deadline and any(_alive(p) for p in pids):
        time.sleep(0.1)
    subprocess.run(["tmux", "kill-session", "-t", f"={tmux_name}"], capture_output=True)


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
            "installed": _is_installed(svc),
            "autostart": bool(st.get("autostart", False)),
            "remote_url": remote_url,
            "started_at": st.get("started_at") if is_up else None,
        })
    return result


def start_rc_service(service_id: str) -> dict[str, Any]:
    with _lock:
        return _start_rc_service(service_id)


def _start_rc_service(service_id: str) -> dict[str, Any]:
    if _shutdown.is_set():
        raise RuntimeError("Hubben er ved at lukke")
    services = {s["id"]: s for s in _discover_services()}
    svc = services.get(service_id)
    if not svc:
        raise ValueError(f"Ukendt tjeneste: {service_id}")
    if not _is_installed(svc):
        raise RuntimeError(f"{'Claude' if svc['kind'] == 'claude-rc' else 'Antigravity'} er ikke installeret")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{service_id}.log"
    tmux_name = f"{RC_PREFIX}{service_id}"

    # Stop eksisterende hvis den allerede kører
    if tmux_name in _tmux_running():
        _stop_session(tmux_name)

    cwd = Path(svc["cwd"])
    if not cwd.exists():
        cwd = HOME

    wrapped = f"exec bash -lc {shlex.quote(svc['cmd'])}"
    proc = subprocess.run(
        ["tmux", "new-session", "-d", "-s", tmux_name, "-c", str(cwd), wrapped],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Kunne ikke starte {service_id}: {proc.stderr.strip()}")

    # Log output via pipe-pane så brugeren kan se logs & fange remote-URL'er
    subprocess.run(
        ["tmux", "pipe-pane", "-t", f"={tmux_name}:", "-o", f"cat >> {shlex.quote(str(log_path))}"],
        capture_output=True,
    )

    state = _load_state()
    entry = state.get(service_id, {})
    entry["started_at"] = int(time.time())
    entry.pop("stopped", None)
    state[service_id] = entry
    _save_state(state)
    return {"id": service_id, "running": True}


def stop_rc_service(service_id: str) -> dict[str, Any]:
    with _lock:
        # Husk, at brugeren selv har stoppet den, så overvågningen ikke starter den igen.
        state = _load_state()
        state.setdefault(service_id, {})["stopped"] = True
        _save_state(state)
        if service_id == "agy-remote-control" and shutil.which("agy"):
            subprocess.run(["agy", "remote-control", "stop"], capture_output=True)
        _stop_session(f"{RC_PREFIX}{service_id}")
    return {"id": service_id, "running": False}


def restart_running_services() -> dict[str, Any]:
    """Lukker alle kørende agenter pænt og starter dem igen, så de bruger den nyeste version."""
    with _lock:
        services = [s for s in list_rc_services() if s["running"] and s["installed"]]
        if any(s["id"] == "agy-remote-control" for s in services):
            subprocess.run(["agy", "remote-control", "stop"], capture_output=True)
        if services:
            with ThreadPoolExecutor(max_workers=len(services)) as pool:
                list(pool.map(lambda s: _stop_session(f"{RC_PREFIX}{s['id']}"), services))
        restarted: list[str] = []
        failed: list[str] = []
        for svc in services:
            try:
                _start_rc_service(svc["id"])
                restarted.append(svc["name"])
            except Exception as exc:
                failed.append(f"{svc['name']}: {exc}")
    return {"restarted": restarted, "failed": failed}


def set_rc_autostart(service_id: str, enabled: bool) -> dict[str, Any]:
    with _lock:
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


def boot_autostart_services(retry: bool = False) -> None:
    """Starter tjenester med autostart. Med `retry` springes dem over, som brugeren selv har stoppet."""
    services = {s["id"]: s for s in _discover_services()}
    for sid, st in _load_state().items():
        svc = services.get(sid)
        if not svc or not st.get("autostart") or not _is_installed(svc):
            continue
        with _lock:
            if _shutdown.is_set():
                return
            if retry and _load_state().get(sid, {}).get("stopped"):
                continue
            # Antigravity kører videre i baggrunden, efter at dens tmux-session er lukket.
            up = f"{RC_PREFIX}{sid}" in _tmux_running() or (sid == "agy-remote-control" and _agy_rc_status()[0])
            if up:
                continue
            try:
                _start_rc_service(sid)
            except Exception as exc:
                print(f"[AI-CLI-Hub] Autostart fejlede for {sid}: {exc}", flush=True)


def start_rc_watch() -> None:
    """Prøver igen hvert halve minut, hvis en agent med autostart er stoppet af sig selv."""
    def _loop() -> None:
        while not _shutdown.wait(RETRY_S):
            try:
                boot_autostart_services(retry=True)
            except Exception as exc:
                print(f"[AI-CLI-Hub] Overvågning af Remote Control fejlede: {exc}", flush=True)

    threading.Thread(target=_loop, name="rc-watch", daemon=True).start()


def shutdown_rc_services() -> None:
    """Lukker alle agenter pænt samtidig, når hubben selv lukkes. Autostart ændres ikke."""
    _shutdown.set()
    with _lock:
        names = [n for n in _tmux_running() if n.startswith(RC_PREFIX)]
        if names:
            with ThreadPoolExecutor(max_workers=len(names)) as pool:
                list(pool.map(_stop_session, names))
