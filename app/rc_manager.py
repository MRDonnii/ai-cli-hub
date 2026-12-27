from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app import accounts, filer, handover, ram_guard, spar

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
LOG_DIR = DATA_DIR / "logs"
STATE_FILE = DATA_DIR / "rc_state.json"
CLAUDE_RC_DIR = HOME / ".config" / "claude-rc"
RC_PREFIX = "rc-"
STOP_GRACE_S = 10.0
RETRY_S = 30
OWNER_OPTION = "@aihub_data"
LOST_AFTER_S = 180
MAX_LOST_WAIT_S = 1800
HEALTHY_S = 120  # har en agent kørt så længe, var starten ikke fejlet
QUICK_RETRIES = 4  # så mange forsøg hvert halve minut, før pauserne bliver længere
MAX_RETRY_WAIT_S = 1800

_lock = threading.RLock()  # start og stop: kan være optaget i flere sekunder
_state_lock = threading.Lock()  # kun den gemte tilstand: holdes aldrig længe
_shutdown = threading.Event()

URL_RE = re.compile(r"https://[^\s\x1b\"'<>]+")


def _load_state() -> dict[str, dict[str, Any]]:
    return filer.peek(STATE_FILE, {})


def _save_state(state: dict[str, dict[str, Any]]) -> None:
    with contextlib.suppress(filer.FilFejl):  # tjenesterne skal køre videre, også når deres valg ikke kan gemmes. Siden fortæller det
        filer.write(STATE_FILE, state)


def _update_state(service_id: str, **changes: Any) -> None:
    """Ændrer en tjenestes gemte felter. None fjerner feltet."""
    with _state_lock:
        state = _load_state()
        entry = state.setdefault(service_id, {})
        for key, value in changes.items():
            if value is None:
                entry.pop(key, None)
            else:
                entry[key] = value
        _save_state(state)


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
            hub_account = f"claude-{rc_account}" if accounts.get(f"claude-{rc_account}") else "claude-primary"
            if (accounts.get(hub_account) or {}).get("removed"):
                continue
            cmd = spar.export(hub_account) + accounts.shell(hub_account, (
                f"cd {shlex.quote(rc_dir)} && exec claude remote-control"
                f" --name {shlex.quote(rc_name)} --remote-control-session-name-prefix {shlex.quote(raw_name)}"
                # Uden valget her spørger Claude i git-mapper, og så kommer agenten aldrig på.
                " --spawn same-dir"
            ))
            services.append({
                "id": f"claude-{sid}",
                "kind": "claude-rc",
                "name": rc_name,
                "account": rc_account,
                "hub_account": hub_account,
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


def _sessions() -> dict[str, bool]:
    """Alle tmux-sessioner, og om programmet i dem stadig kører."""
    proc = subprocess.run(["tmux", "list-panes", "-a", "-F", "#{session_name}\t#{pane_dead}"], capture_output=True, text=True)
    out: dict[str, bool] = {}
    for line in proc.stdout.splitlines():
        name, _, dead = line.partition("\t")
        out[name] = out.get(name, False) or dead != "1"
    return out


def _tmux_running() -> set[str]:
    return {name for name, alive in _sessions().items() if alive}


MAX_LOG_BYTES = 5_000_000
KEEP_LOG_BYTES = 1_000_000


def trim_logs() -> None:
    """Holder tjenesternes logs små. Remote Control tegner skærmen løbende og fylder ellers flere GB om måneden."""
    for path in LOG_DIR.glob("*.log"):
        lock_path = path.with_name(f"{path.name}.trim.lock")
        try:
            if path.stat().st_size <= MAX_LOG_BYTES:
                continue
            with open(lock_path, "a") as lock_fh:
                fcntl.flock(lock_fh, fcntl.LOCK_EX)
                with path.open("r+b") as f:
                    f.seek(0, os.SEEK_END)
                    size = f.tell()
                    if size <= MAX_LOG_BYTES:
                        continue
                    f.seek(size - KEEP_LOG_BYTES, os.SEEK_SET)
                    tail = f.read()
                    end = f.tell()
                    f.seek(0)
                    f.write(tail)
                    # Det, pipe-pane har skrevet imens, flyttes med, før filen kortes af.
                    f.seek(end)
                    extra = f.read()
                    f.seek(len(tail))
                    f.write(extra)
                    f.truncate(len(tail) + len(extra))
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


def _own_sessions() -> list[str]:
    """Kun de agenter, denne hub selv har startet. En prøvekopi må aldrig lukke den rigtige hubs agenter."""
    proc = subprocess.run(
        ["tmux", "list-sessions", "-F", f"#{{session_name}}\t#{{{OWNER_OPTION}}}"], capture_output=True, text=True
    )
    rows = [line.split("\t", 1) for line in proc.stdout.splitlines() if "\t" in line]
    return [name for name, owner in rows if name.startswith(RC_PREFIX) and owner == str(DATA_DIR.resolve())]


# Statuslinjen står helt til venstre. Under den står samtalernes navne rykket fire tegn ind, og de må ikke forveksles med den.
_CONNECTION_RE = re.compile(r"^[^\w\s]* ?(Connected|Attached|Connecting|Reconnecting|Disconnected|Failed|Error)\b")
_QUESTION_RE = re.compile(r"Trust this folder\?|Choose \[|[\[(][yY]/[nN][\])]")


def _connection(tmux_name: str) -> str | None:
    """Aflæser forbindelsen på Claudes egen skærm: connected, lost, waiting (kræver svar) eller None (ukendt)."""
    proc = subprocess.run(["tmux", "capture-pane", "-p", "-t", f"={tmux_name}:"], capture_output=True, text=True)
    for line in reversed(proc.stdout.splitlines()):
        if not line.startswith("    ") and _QUESTION_RE.search(line):
            return "waiting"
        m = _CONNECTION_RE.match(line)
        if m:
            return "connected" if m.group(1) in ("Connected", "Attached") else "lost"
    return None


def _exit_text(tmux_name: str) -> str:
    """Det sidste, en stoppet agent skrev, så man kan se, hvorfor den ikke kører."""
    target = f"={tmux_name}:"
    # Med historikken (-S -), for tmux ruller skærmen en linje op, når programmet stopper.
    screen = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-S", "-", "-t", target], capture_output=True, text=True).stdout
    lines = [" ".join(line.split()) for line in screen.splitlines()]
    lines = [line for line in lines if re.search(r"\w", line) and not line.startswith("Pane is dead")]
    if lines:
        return " · ".join(lines[-3:])[-400:]
    code = subprocess.run(["tmux", "display-message", "-p", "-t", target, "#{pane_dead_status}"], capture_output=True, text=True)
    return f"Den stoppede uden besked (kode {code.stdout.strip() or '?'})."


def _claude_reachable() -> bool:
    try:
        socket.create_connection(("api.anthropic.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


def _agy_rc_status() -> tuple[bool, str | None]:
    if not shutil.which("agy"):
        return False, None
    try:
        proc = subprocess.run(["agy", "remote-control", "status"], capture_output=True, text=True, timeout=6)
    except (OSError, subprocess.TimeoutExpired):
        return False, None
    # Hele ordet: "inactive" indeholder også "active".
    up = proc.returncode == 0 and bool(re.search(r"^Daemon status:\s*(active|running|connected)\b", proc.stdout, re.M | re.I))
    return up, ("https://antigravity.google.com" if up else None)


def _agy_stop() -> None:
    try:
        subprocess.run(["agy", "remote-control", "stop"], capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _is_installed(svc: dict[str, Any]) -> bool:
    return bool(shutil.which("claude" if svc["kind"] == "claude-rc" else "agy"))


def _agent_pids(tmux_name: str) -> list[int]:
    """Selve agentens processer i tmux-sessionen, ikke skallen omkring dem."""
    out = subprocess.run(["tmux", "list-panes", "-s", "-t", f"={tmux_name}:", "-F", "#{pane_dead} #{pane_pid}"], capture_output=True, text=True)
    # Et stoppet programs nummer kan være genbrugt af et andet program, så dem springes over.
    todo = [int(line.split()[1]) for line in out.stdout.splitlines() if line.startswith("0 ")]
    children: dict[int, list[int]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            children.setdefault(int(stat.read_text(errors="replace").rsplit(")", 1)[1].split()[1]), []).append(int(stat.parent.name))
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
        return Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()[0] != "Z"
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
    sessions = _sessions()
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
            is_up = sessions.get(tmux_name, False)
            remote_url = _extract_last_url(log_path) if is_up else None
        stopped = bool(st.get("stopped")) and not is_up
        fail = _fails.get(sid) if not is_up and not stopped else None
        error = (fail or {}).get("error") or ""
        if not error and not is_up and not stopped and tmux_name in sessions and sid != "agy-remote-control":
            error = _exit_text(tmux_name)
        result.append({
            "id": sid,
            "kind": svc["kind"],
            "name": svc["name"],
            "account": svc["account"],
            "hub_account": svc.get("hub_account") or "agy",
            "cwd": svc["cwd"],
            "running": is_up,
            "installed": _is_installed(svc),
            "autostart": bool(st.get("autostart", False)),
            "stopped": stopped,
            "error": error,
            "attempts": fail["count"] if fail else 0,
            "next_try": int(fail["next"]) if fail and st.get("autostart") else None,
            "connection": _connection(tmux_name) if is_up and svc["kind"] == "claude-rc" else None,
            "remote_url": remote_url,
            "started_at": st.get("started_at") if is_up else None,
        })
    return result


def start_rc_service(service_id: str) -> dict[str, Any]:
    with _lock:
        _fails.pop(service_id, None)
        return _start_rc_service(service_id)


def _done() -> bool:
    """Hubben lukker, eller en nyere udgave passer nu agenterne."""
    return _shutdown.is_set() or not handover.is_active()


def _start_rc_service(service_id: str) -> dict[str, Any]:
    if _done():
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
    if tmux_name in _sessions():
        _stop_session(tmux_name)

    cwd = Path(svc["cwd"])
    if not cwd.exists():
        cwd = HOME

    wrapped = f"exec bash -lc {shlex.quote(ram_guard.raising() + '; ' + svc['cmd'])}"
    target = f"={tmux_name}:"
    # Alt i ét tmux-kald, så det første output også kommer med i loggen. Med remain-on-exit bliver skærmen
    # stående, når agenten stopper, så man kan læse hvorfor. Skærmen er stor nok til 32 samtaler.
    proc = subprocess.run(
        [
            "tmux", "new-session", "-d", "-s", tmux_name, "-x", "160", "-y", "60", "-c", str(cwd), wrapped, ";",
            "set-option", "-w", "-t", target, "remain-on-exit", "on", ";",
            "set-option", "-t", target, OWNER_OPTION, str(DATA_DIR.resolve()), ";",
            "pipe-pane", "-t", target, "-o", f"cat >> {shlex.quote(str(log_path))}",
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 and tmux_name not in _sessions():
        raise RuntimeError(f"Kunne ikke starte {service_id}: {proc.stderr.strip()}")

    _update_state(service_id, started_at=int(time.time()), stopped=None)
    _lost.pop(service_id, None)  # en nystartet agent får hele ventetiden til at forbinde
    return {"id": service_id, "running": True}


def stop_rc_service(service_id: str) -> dict[str, Any]:
    with _lock:
        if _done():
            raise RuntimeError("Hubben er ved at skifte version. Prøv igen.")
        # Husk, at brugeren selv har stoppet den, så den ikke starter igen af sig selv.
        _update_state(service_id, stopped=True)
        _fails.pop(service_id, None)
        if service_id == "agy-remote-control" and shutil.which("agy"):
            _agy_stop()
        _stop_session(f"{RC_PREFIX}{service_id}")
    return {"id": service_id, "running": False}


def restart_running_services() -> dict[str, Any]:
    """Lukker alle kørende agenter pænt og starter dem igen, så de bruger den nyeste version."""
    with _lock:
        if _done():
            raise RuntimeError("Hubben er ved at skifte version. Prøv igen.")
        services = [s for s in list_rc_services() if s["running"] and s["installed"]]
        if any(s["id"] == "agy-remote-control" for s in services):
            _agy_stop()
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


def _has_live_children(pids: list[int]) -> bool:
    """True hvis en af processerne har levende underprocesser (aktivt agentarbejde)."""
    if not pids:
        return False
    parent_set = set(pids)
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            parts = stat.read_text(errors="replace").rsplit(")", 1)[1].split()
            state, ppid = parts[0], int(parts[1])
            if ppid in parent_set and state != "Z":
                return True
        except (OSError, IndexError, ValueError):
            continue
    return False


def _service_busy(svc: dict[str, Any]) -> bool:
    """True hvis RC-tjenesten har aktivt arbejde eller venter på brugersvar."""
    if svc.get("connection") == "waiting":
        return True
    tmux_name = f"{RC_PREFIX}{svc['id']}"
    pids = _agent_pids(tmux_name)
    return _has_live_children(pids)


def restart_idle_services() -> dict[str, Any]:
    """Genstarter kun kørende Claude-sessioner, hvor intet arbejder. Antigravity kører uden for tmux, så den kan ikke ses og røres ikke."""
    with _lock:
        if _done():
            raise RuntimeError("Hubben er ved at skifte version. Prøv igen.")
        idle: list[dict[str, Any]] = []
        skipped: list[str] = []
        for svc in list_rc_services():
            if svc["running"] and svc["installed"] and svc["kind"] == "claude-rc":
                if _service_busy(svc):
                    skipped.append(svc["name"])
                else:
                    idle.append(svc)
        if idle:
            with ThreadPoolExecutor(max_workers=len(idle)) as pool:
                list(pool.map(lambda s: _stop_session(f"{RC_PREFIX}{s['id']}"), idle))
        restarted: list[str] = []
        failed: list[str] = []
        for svc in idle:
            try:
                _start_rc_service(svc["id"])
                restarted.append(svc["name"])
            except Exception as exc:
                failed.append(f"{svc['name']}: {exc}")
    return {"restarted": restarted, "failed": failed, "skipped": skipped}


def health_summary() -> dict[str, Any]:
    """Sammendrag af RC-tjenester, fejltællere og ventende sessioner til driftshelbred."""
    try:
        services = list_rc_services()
    except Exception as exc:
        return {
            "total": 0,
            "running": 0,
            "autostart": 0,
            "waiting": [],
            "lost": [],
            "errors": [],
            "fails": {k: dict(v) for k, v in _fails.items()},
            "error": str(exc),
        }
    waiting = [s["id"] for s in services if s.get("connection") == "waiting"]
    lost = [s["id"] for s in services if s.get("connection") == "lost"]
    errors = [
        {"id": s["id"], "name": s["name"], "error": s["error"], "attempts": s["attempts"]}
        for s in services
        if s.get("error")
    ]
    return {
        "total": len(services),
        "running": sum(1 for s in services if s.get("running")),
        "autostart": sum(1 for s in services if s.get("autostart")),
        "waiting": waiting,
        "lost": lost,
        "errors": errors,
        "fails": {k: dict(v) for k, v in _fails.items()},
    }


def set_rc_autostart(service_id: str, enabled: bool) -> dict[str, Any]:
    if enabled:
        # Slår man autostart til, skal agenten også starte, selv om man tidligere har stoppet den.
        _update_state(service_id, autostart=True, stopped=None)
    else:
        _update_state(service_id, autostart=False)
    return {"id": service_id, "autostart": bool(enabled)}


def rc_terminal_command(service_id: str) -> tuple[str, str]:
    """Titel og kommando, der åbner agentens egen skærm, så man kan svare på et spørgsmål."""
    svc = next((s for s in _discover_services() if s["id"] == service_id), None)
    if not svc:
        raise ValueError(f"Ukendt tjeneste: {service_id}")
    tmux_name = f"{RC_PREFIX}{service_id}"
    if tmux_name not in _sessions():
        raise RuntimeError("Agenten kører ikke")
    return svc["name"], f"env -u TMUX tmux attach-session -t {shlex.quote('=' + tmux_name)}"


def get_rc_logs(service_id: str, max_bytes: int = 24000) -> str:
    log_path = LOG_DIR / f"{service_id}.log"
    if not log_path.exists():
        return "(Ingen log endnu)"
    data = log_path.read_bytes()
    if len(data) > max_bytes:
        data = data[-max_bytes:]
    return data.decode("utf-8", errors="replace")


_fails: dict[str, dict[str, Any]] = {}  # agenter, der stopper lige efter start


def _count_failure(service_id: str, started_at: int, error: str) -> dict[str, Any]:
    """Tæller en fejlet start med. Efter nogle hurtige forsøg bliver pausen længere for hver gang."""
    count = (_fails.get(service_id) or {}).get("count", 0) + 1
    extra = min(count - QUICK_RETRIES, 10)
    wait = min(60 * 2 ** (extra - 1), MAX_RETRY_WAIT_S) if extra > 0 else 0
    _fails[service_id] = {"start": started_at, "count": count, "next": time.time() + wait, "error": error}
    print(f"[AI-CLI-Hub] {service_id} kunne ikke starte ({count}. forsøg): {error[:200]}", flush=True)
    return _fails[service_id]


def boot_autostart_services() -> None:
    """Starter tjenester med autostart, undtagen dem, brugeren selv har stoppet."""
    offline = bool(_fails) and not _claude_reachable()
    services = {s["id"]: s for s in _discover_services()}
    for sid, st in _load_state().items():
        svc = services.get(sid)
        if not svc or not st.get("autostart") or not _is_installed(svc):
            continue
        with _lock:
            if _done():
                return
            st = _load_state().get(sid, {})  # kan være ændret, mens vi ventede på låsen
            if st.get("stopped") or not st.get("autostart"):
                continue
            started = int(st.get("started_at") or 0)
            ran = time.time() - started
            # Antigravity kører videre i baggrunden, efter at dens tmux-session er lukket.
            is_agy = sid == "agy-remote-control"
            sessions = _sessions()
            tmux_name = f"{RC_PREFIX}{sid}"
            if _agy_rc_status()[0] if is_agy else sessions.get(tmux_name, False):
                if ran >= HEALTHY_S:
                    _fails.pop(sid, None)
                continue
            fail = _fails.get(sid)
            if started and ran >= HEALTHY_S and (not fail or fail["start"] != started):
                _fails.pop(sid, None)  # den har kørt fint, så den startes igen med det samme
                fail = None
            elif started and tmux_name in sessions and (not fail or fail["start"] != started):
                text = "Googles agent stoppede igen lige efter start." if is_agy else _exit_text(tmux_name)
                fail = _count_failure(sid, started, text)
            if fail and offline:
                # Uden internet kan ingen starte. Så skal pausen ikke vokse, for agenten skal være der igen med det samme.
                fail["count"], fail["next"] = min(fail["count"], QUICK_RETRIES), 0
            if fail and time.time() < fail["next"]:
                continue
            try:
                _start_rc_service(sid)
            except Exception as exc:
                _count_failure(sid, started, str(exc))


_lost: dict[str, float] = {}  # hvornår forbindelsen forsvandt
_lost_wait: dict[str, float] = {}  # hvor længe der ventes, før agenten genstartes


def reconnect_lost_services() -> None:
    """Genstarter en Claude-agent, der stadig kører, men ikke selv får forbindelsen igen.

    Claude prøver først selv. Uden internet ventes der, for så hjælper en genstart ikke.
    """
    running = _tmux_running()
    states = {
        s["id"]: _connection(f"{RC_PREFIX}{s['id']}")
        for s in _discover_services()
        if s["kind"] == "claude-rc" and f"{RC_PREFIX}{s['id']}" in running
    }
    lost = [sid for sid, st in states.items() if st == "lost"]
    for sid in [s for s in list(_lost) if s not in lost]:
        _lost.pop(sid, None)
    for sid, st in states.items():
        if st == "connected":
            _lost_wait.pop(sid, None)
    if not lost:
        return
    if not _claude_reachable():
        _lost.clear()
        return
    now = time.monotonic()
    for sid in lost:
        wait = _lost_wait.get(sid, LOST_AFTER_S)
        if now - _lost.setdefault(sid, now) < wait:
            continue
        with _lock:
            # Brugeren kan have stoppet eller startet den, mens vi ventede på låsen.
            if _done() or sid not in _lost or _load_state().get(sid, {}).get("stopped") or _connection(f"{RC_PREFIX}{sid}") != "lost":
                continue
            print(f"[AI-CLI-Hub] {sid} har været uden forbindelse i {int(now - _lost.pop(sid))} s. Starter den igen.", flush=True)
            _lost_wait[sid] = min(wait * 2, MAX_LOST_WAIT_S)
            try:
                _start_rc_service(sid)
            except Exception as exc:
                print(f"[AI-CLI-Hub] Kunne ikke starte {sid} igen: {exc}", flush=True)


def start_rc_watch() -> None:
    """Hvert halve minut: start agenter, der er stoppet af sig selv, og genopret tabte forbindelser."""
    def _loop() -> None:
        while not _shutdown.wait(RETRY_S):
            if not handover.is_active():
                continue
            try:
                boot_autostart_services()
                reconnect_lost_services()
            except Exception as exc:
                print(f"[AI-CLI-Hub] Overvågning af Remote Control fejlede: {exc}", flush=True)

    threading.Thread(target=_loop, name="rc-watch", daemon=True).start()


def shutdown_rc_services() -> None:
    """Lukker hubbens egne agenter pænt samtidig, når hubben selv lukkes. Autostart ændres ikke."""
    _shutdown.set()
    with _lock:
        if shutil.which("agy"):
            _agy_stop()
        names = _own_sessions()
        if names:
            with ThreadPoolExecutor(max_workers=len(names)) as pool:
                list(pool.map(_stop_session, names))
