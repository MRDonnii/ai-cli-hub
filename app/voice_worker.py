"""Talegenkendelsen kører i sit eget program, så dens hukommelse bliver givet tilbage, når der ikke tales.

Den fylder 0,7 GB her og næsten 2 GB på grafikkortet. Programmet begynder, når der trykkes på mikrofonen, og slutter selv efter IDLE_S.
Mellem hubben og programmet går der én linje json og derefter lyden, og svaret er én linje json.
"""
from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

IDLE_S = 60 * max(0.05, float(os.environ.get("AI_HUB_VOICE_IDLE_MIN") or 10))
TRANSCRIBE_TIMEOUT_S = float(os.environ.get("AI_HUB_VOICE_TIMEOUT_S") or 55.0)
STATUS_TIMEOUT_S = 5.0
LOAD_TIMEOUT_S = 180.0  # modellen skal først læses ind
DOWNLOAD_TIMEOUT_S = 900.0  # modellen skal først hentes

_proc: subprocess.Popen | None = None
_lock = threading.Lock()
_status_lock = threading.Lock()
_last_status: dict[str, Any] = {
    "device": "unloaded",
    "model": None,
    "compute_type": None,
    "vram_free_mb": None,
    "vram_total_mb": None,
    "loaded": False,
    "error": "",
}


def _update_last_status(**updates: Any) -> dict[str, Any]:
    with _status_lock:
        _last_status.update(updates)
        return dict(_last_status)


def _snapshot_status() -> dict[str, Any]:
    with _status_lock:
        return dict(_last_status)


# --- I hubben ---

def _start() -> subprocess.Popen:
    root = str(Path(__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PYTHONPATH": root,
        "OMP_NUM_THREADS": "4",
        "ORT_NUM_THREADS": "4",
    }
    return subprocess.Popen(
        [sys.executable, "-B", "-P", "-m", "app.voice_worker"],
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )


def _kill_proc() -> None:
    global _proc
    proc, _proc = _proc, None
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.kill()
    except OSError:
        pass
    for pipe in (proc.stdin, proc.stdout):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass
    try:
        proc.wait(2)
    except subprocess.TimeoutExpired:
        pass


def _end() -> None:
    global _proc
    proc, _proc = _proc, None
    if proc is None:
        return
    if proc.stdin is not None:
        try:
            proc.stdin.close()
        except OSError:
            pass
    try:
        proc.wait(0.5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(2)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.stdout is not None:
        try:
            proc.stdout.close()
        except OSError:
            pass


def _read_line_with_timeout(proc: subprocess.Popen, timeout: float) -> bytes:
    if proc.stdout is None:
        raise OSError("Mangler stdout-pipe fra tale-worker")
    ready_fds, _, _ = select.select([proc.stdout], [], [], timeout)
    if not ready_fds:
        raise TimeoutError(f"Talegenkendelsen svarede ikke inden for {int(timeout)} s")
    return proc.stdout.readline()


def _ask_locked(ask: dict[str, Any], data: bytes = b"", timeout: float = TRANSCRIBE_TIMEOUT_S) -> dict[str, Any]:
    """Kører ét kald mod worker-processen mens `_lock` allerede holdes."""
    global _proc
    payload = json.dumps({**ask, "size": len(data)}).encode() + b"\n" + data
    for last in (False, True):
        if _proc is None or _proc.poll() is not None:
            _end()
            _proc = _start()
        try:
            if _proc.stdin is None:
                raise OSError("Mangler stdin-pipe til tale-worker")
            _proc.stdin.write(payload)
            _proc.stdin.flush()
            line = _read_line_with_timeout(_proc, timeout)
            if line:
                got = json.loads(line)
                if "error" in got:
                    _update_last_status(error=str(got["error"]))
                    raise RuntimeError(got["error"])
                return got
        except TimeoutError as exc:
            _kill_proc()
            _update_last_status(loaded=False, device="unloaded", model=None, compute_type=None, error=str(exc))
            raise RuntimeError("Talegenkendelsen svarede ikke i tide. Prøv igen.") from None
        except OSError:
            pass
        _end()
        if last:
            _update_last_status(loaded=False, device="unloaded", model=None, compute_type=None, error="Talegenkendelsen stoppede.")
            raise RuntimeError("Talegenkendelsen stoppede. Prøv igen.")
    raise AssertionError


def _ask(ask: dict[str, Any], data: bytes = b"", timeout: float = TRANSCRIBE_TIMEOUT_S) -> dict[str, Any]:
    """Ét ad gangen. Lukkede programmet sig lige nu, startes det igen."""
    with _lock:
        return _ask_locked(ask, data, timeout=timeout)


def _downloaded() -> bool:
    from app import voice_manager as v

    name = v.WHISPER_MODEL_NAME
    return Path(name).is_dir() or any(v.MODEL_CACHE_DIR.glob(f"models--*{name.replace('/', '--')}/snapshots/*/model.bin"))


def _transcribe_timeout() -> float:
    """Kort frist, når modellen er inde på grafikkortet. Længere, når den skal hentes, læses ind eller køre på processoren."""
    if _proc is None or _proc.poll() is not None or not _snapshot_status().get("loaded"):
        return LOAD_TIMEOUT_S if _downloaded() else DOWNLOAD_TIMEOUT_S
    return TRANSCRIBE_TIMEOUT_S * (4 if _snapshot_status().get("device") == "cpu" else 1)


def transcribe(data: bytes, filename: str, language: str, before: str, words: list[str]) -> dict[str, Any]:
    if not data:
        raise ValueError("Tom lydfil")
    got = _ask({"filename": filename, "language": language, "before": before, "words": words}, data, timeout=_transcribe_timeout())
    _update_last_status(
        device=got.get("device") or _snapshot_status().get("device") or "unloaded",
        model=got.get("model"),
        loaded=True,
        error="",
    )
    return got


def ready() -> None:
    """Der er trykket på mikrofonen: gør klar, mens der tales. Venter ikke hvis låsen er optaget."""
    def warm() -> None:
        if not _lock.acquire(blocking=False):
            return
        try:
            got = _ask_locked({"cmd": "ready"}, timeout=LOAD_TIMEOUT_S if _downloaded() else DOWNLOAD_TIMEOUT_S)
            if isinstance(got.get("status"), dict):
                _update_last_status(**got["status"])
        except (RuntimeError, OSError) as exc:
            print(f"[AI-CLI-Hub] Talegenkendelsen kom ikke i gang: {exc}", flush=True)
        finally:
            _lock.release()

    if not _lock.locked():
        threading.Thread(target=warm, daemon=True).start()


def status() -> dict[str, Any]:
    """Returnerer worker- og modelstatus uden at blokere længe bag en aktiv transskription."""
    if not _lock.acquire(timeout=0.2):
        snap = _snapshot_status()
        proc = _proc
        snap["worker_alive"] = proc is not None and proc.poll() is None
        snap["busy"] = True
        return snap

    try:
        proc = _proc
        if proc is None or proc.poll() is not None:
            from app import voice_manager as v

            free_mb, total_mb = v._query_vram()
            snap = _update_last_status(
                device="unloaded",
                model=None,
                compute_type=None,
                vram_free_mb=free_mb,
                vram_total_mb=total_mb,
                loaded=False,
            )
            snap["worker_alive"] = False
            snap["busy"] = False
            return snap

        try:
            got = _ask_locked({"cmd": "status"}, timeout=STATUS_TIMEOUT_S)
            snap = _update_last_status(**got)
            snap["worker_alive"] = _proc is not None and _proc.poll() is None
            snap["busy"] = False
            return snap
        except (RuntimeError, OSError) as exc:
            snap = _update_last_status(error=str(exc))
            snap["worker_alive"] = _proc is not None and _proc.poll() is None
            snap["busy"] = False
            return snap
    finally:
        _lock.release()


def close() -> None:
    """Hukommelsen er ved at slippe op eller hubben lukker. Idempotent og hurtig."""
    if _proc is None:
        return
    if _lock.acquire(timeout=0.05):
        try:
            _end()
            _update_last_status(device="unloaded", model=None, compute_type=None, loaded=False)
        finally:
            _lock.release()


def first() -> None:
    """Hentes modellen først, når nogen taler, ville de vente længe. Derfor hentes den, når hubben starter, hvis den mangler."""
    if not _downloaded():
        ready()


# --- I programmet ---

def _serve() -> None:
    # Svarene har deres egen vej ud. Alt andet, der skrives, kommer i hubbens log.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    from app import ram_guard

    ram_guard.few_arenas()
    ram_guard.raise_score(os.getpid(), ram_guard.AGENT)  # skal noget lukkes, er det bedre end hubben
    from app import voice_manager as v

    source = sys.stdin.buffer
    while True:
        if not select.select([source], [], [], IDLE_S)[0] or not (line := source.readline()):
            return
        ask = json.loads(line)
        data = source.read(ask.pop("size"))
        try:
            cmd = ask.pop("cmd", None)
            if cmd == "status":
                got = v.status()
            elif cmd == "ready" or ask.pop("ready", False):
                v.prewarm_whisper_model()
                got = {"ok": True, "status": v.status()}
            else:
                got = v.transcribe_audio_bytes(data, **ask)
        except Exception as exc:
            got = {"error": str(exc) or type(exc).__name__}
        out.write(json.dumps(got).encode() + b"\n")
        out.flush()


if __name__ == "__main__":
    try:
        _serve()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    sys.stdout.flush()
    os._exit(0)  # grafikkortets programmer kan ellers gå ned under oprydningen
