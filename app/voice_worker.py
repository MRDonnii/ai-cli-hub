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
_proc: subprocess.Popen | None = None
_lock = threading.Lock()


# --- I hubben ---

def _start() -> subprocess.Popen:
    root = str(Path(__file__).resolve().parents[1])
    return subprocess.Popen([sys.executable, "-B", "-P", "-m", "app.voice_worker"], cwd=root, env={**os.environ, "PYTHONPATH": root},
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def _ask(ask: dict[str, Any], data: bytes = b"") -> dict[str, Any]:
    """Ét ad gangen. Lukkede programmet sig lige nu, startes det igen."""
    global _proc
    with _lock:
        for last in (False, True):
            if _proc is None or _proc.poll() is not None:
                _end()
                _proc = _start()
            try:
                _proc.stdin.write(json.dumps({**ask, "size": len(data)}).encode() + b"\n" + data)
                _proc.stdin.flush()
                if line := _proc.stdout.readline():
                    got = json.loads(line)
                    if "error" in got:
                        raise RuntimeError(got["error"])
                    return got
            except OSError:
                pass
            _end()
            if last:
                raise RuntimeError("Talegenkendelsen stoppede. Prøv igen.")
    raise AssertionError


def _end() -> None:
    global _proc
    proc, _proc = _proc, None
    if proc is None:
        return
    for pipe in (proc.stdin, proc.stdout):
        try:
            pipe.close()
        except OSError:
            pass
    try:
        proc.wait(3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def transcribe(data: bytes, filename: str, language: str, before: str, words: list[str]) -> dict[str, Any]:
    if not data:
        raise ValueError("Tom lydfil")
    return _ask({"filename": filename, "language": language, "before": before, "words": words}, data)


def ready() -> None:
    """Der er trykket på mikrofonen: gør klar, mens der tales. Venter ikke."""
    def warm() -> None:
        try:
            _ask({"ready": True})
        except (RuntimeError, OSError) as exc:
            print(f"[AI-CLI-Hub] Talegenkendelsen kom ikke i gang: {exc}", flush=True)

    if not _lock.locked():
        threading.Thread(target=warm, daemon=True).start()


def close() -> None:
    """Hukommelsen er ved at slippe op. Er der nogen, der taler lige nu, bliver den kørende."""
    if _lock.acquire(blocking=False):
        try:
            _end()
        finally:
            _lock.release()


def first() -> None:
    """Hentes modellen først, når nogen taler, ville de vente længe. Derfor hentes den, når hubben starter, hvis den mangler."""
    from app import voice_manager as v

    if not Path(v.WHISPER_MODEL_NAME).is_dir() and not any(v.MODEL_CACHE_DIR.glob(f"models--*{v.WHISPER_MODEL_NAME.replace('/', '--')}/snapshots/*/model.bin")):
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
            if ask.pop("ready", False):
                v.prewarm_whisper_model()
                got: dict[str, Any] = {"ok": True}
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
