"""Samtale med stemmen: hubbens egen danske stemme og det, der er sagt højt.

Stemmen (Piper, da_DK talesyntese) er et selvstændigt program. Det hentes først, når nogen slår det til, og ligger i /data/vendor."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.auth import get_current_user
from app.voice_manager import WHISPER_INITIAL_PROMPT

router = APIRouter()
HERE = Path(__file__).parent
HOME = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "vendor" / "piper-1.9.2-da"
SOURCE = "https://huggingface.co/rhasspy/piper-voices/resolve/97f2183611472245675bc257b5849a85ad0e853e/da/da_DK/talesyntese/medium/da_DK-talesyntese-medium.onnx"
FILES = {
    "stemme.onnx": (SOURCE, "b9271efd25f7b8494bbd28d48dd675c8c119daa284f3ee488008935f515f1241"),
    "stemme.onnx.json": (f"{SOURCE}.json", "89fe13bd251406cc0088570d103ea7ac35823211d8466faf913268ab8506f41b"),
}
NEEDED = 600 * 1024 * 1024
IDLE = 600

_job: dict[str, Any] = {"state": "", "step": "", "error": ""}
_job_lock = threading.Lock()


# --- Hentning ---
def _status() -> dict[str, Any]:
    if _job["state"] == "henter":
        return {"state": "henter", "step": _job["step"]}
    if HOME.is_dir():
        return {"state": "klar"}
    return {"state": "mangler", "error": _job["error"]}


def _fetch(url: str, want: str, target: Path) -> None:
    got = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=30) as resp, target.open("wb") as f:
        total, have = int(resp.headers.get("Content-Length") or 0), 0
        while chunk := resp.read(1 << 18):
            f.write(chunk)
            got.update(chunk)
            have += len(chunk)
            if total > 1 << 20:
                _job["step"] = f"Henter stemmen, {have * 100 // total} %"
    if got.hexdigest() != want:
        raise ValueError("Filen blev ikke hentet rigtigt. Prøv igen.")


def _install() -> None:
    part = HOME.with_suffix(".henter")
    try:
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        if shutil.disk_usage(part).free < NEEDED:
            raise ValueError("Der er ikke plads nok på disken. Stemmen skal bruge 600 MB, mens den hentes.")
        for name, (url, want) in FILES.items():
            _fetch(url, want, part / name)
        _job["step"] = "Gør stemmen klar"
        subprocess.run([sys.executable, "-m", "venv", str(part / "venv")], check=True, capture_output=True, timeout=120)
        subprocess.run(
            [part / "venv/bin/python", "-m", "pip", "install", "-q", "--no-cache-dir", "--disable-pip-version-check", "--require-hashes", "--only-binary", ":all:", "-r", HERE / "speech_requirements.txt"],
            check=True, capture_output=True, timeout=900,
        )
        # Den skal kunne tale, før den bliver taget i brug.
        test = subprocess.run(_command(part), input=b'{"text": "Hej.", "rate": 1}\n', capture_output=True, timeout=90)
        if len(test.stdout) < 2000:
            raise ValueError("Stemmen kan ikke køre på denne maskine.")
        part.rename(HOME)
        _job["error"] = ""
    except subprocess.CalledProcessError as exc:
        print(f"[AI-CLI-Hub] Stemmen kunne ikke gøres klar: {exc.stderr[-800:]!r}", flush=True)
        _job["error"] = "Stemmen kunne ikke gøres klar. Prøv igen om lidt."
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _job["error"] = str(exc) if type(exc) is ValueError else "Stemmen kunne ikke hentes. Har hubben forbindelse til nettet?"
        print(f"[AI-CLI-Hub] Stemmen kunne ikke hentes: {exc!r}", flush=True)
    finally:
        shutil.rmtree(part, ignore_errors=True)
        _job["state"] = ""


# --- Oplæsning ---
def _command(home: Path) -> list[str]:
    return [str(home / "venv/bin/python"), "-I", str(HERE / "speech_worker.py"), str(home / "stemme.onnx")]


class _Reader:
    """Programmet holdes i gang, mens der tales, så hver sætning kun tager et øjeblik."""

    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()
        self.used = 0.0
        self.nap: asyncio.Task[None] | None = None

    async def start(self) -> asyncio.subprocess.Process:
        self.used = time.monotonic()
        if self.proc is None or self.proc.returncode is not None:
            self.proc = await asyncio.create_subprocess_exec(
                *_command(HOME), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            self.nap = asyncio.create_task(self._sleep(self.proc))
        return self.proc

    async def _sleep(self, proc: asyncio.subprocess.Process) -> None:
        while (left := self.used + IDLE - time.monotonic()) > 0:
            await asyncio.sleep(left)
        async with self.lock:
            self.stop(proc)

    def stop(self, proc: asyncio.subprocess.Process | None = None) -> None:
        proc = proc or self.proc
        if proc and proc.returncode is None:
            proc.kill()
        if proc is self.proc:
            self.proc = None

    async def say(self, text: str, rate: float) -> bytes:
        async with self.lock:
            proc = await self.start()
            try:
                proc.stdin.write(json.dumps({"text": text, "rate": rate}).encode() + b"\n")
                await proc.stdin.drain()
                async with asyncio.timeout(45):
                    size = struct.unpack("<I", await proc.stdout.readexactly(4))[0]
                    return await proc.stdout.readexactly(size)
            except BaseException:  # også når telefonen lægger på midt i: ellers hører det næste svar til den forrige sætning
                self.stop(proc)
                raise


_reader = _Reader()


class SayBody(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    rate: float = Field(1, ge=.5, le=2)


@router.get("/api/speech")
async def api_speech(warm: bool = False, _user: str = Depends(get_current_user)):
    status = _status()
    if warm and status["state"] == "klar":
        async with _reader.lock:
            await _reader.start()
    return status


@router.post("/api/speech/install")
async def api_speech_install(_user: str = Depends(get_current_user)):
    with _job_lock:
        if _job["state"] != "henter" and not HOME.is_dir():
            _job.update(state="henter", step="Henter stemmen", error="")
            threading.Thread(target=_install, daemon=True).start()
    return _status()


@router.delete("/api/speech")
async def api_speech_remove(_user: str = Depends(get_current_user)):
    async with _reader.lock:
        _reader.stop()
        gone = HOME.with_suffix(".slettes")
        try:
            if HOME.is_dir():
                shutil.rmtree(gone, ignore_errors=True)  # en rest fra sidst må ikke spærre
                HOME.rename(gone)  # helt eller slet ikke: en halv stemme må ikke se klar ud
            if gone.is_dir():
                await asyncio.to_thread(shutil.rmtree, gone)
        except OSError:
            raise HTTPException(status_code=500, detail="Hubbens stemme kunne ikke fjernes. Prøv igen.")
    return _status()


@router.post("/api/speech/say")
async def api_speech_say(body: SayBody, _user: str = Depends(get_current_user)):
    if not HOME.is_dir():
        raise HTTPException(status_code=409, detail="Hubbens stemme er ikke hentet")
    try:
        sound = await _reader.say(body.text, body.rate)
    except (OSError, asyncio.IncompleteReadError, TimeoutError):
        sound = b""
    if not sound:
        raise HTTPException(status_code=502, detail="Stemmen svarede ikke")
    return Response(sound, media_type="audio/wav")


# --- Det, der er sagt højt ---
SPOKEN = (
    "Brugeren taler med dig og får svaret læst højt. Svar, som man taler: kort, i hele sætninger og uden overskrifter, tabeller og lange lister. "
    "Kode, stier og adresser læses ikke op, så skriv dem kun, når der er brug for dem, og fortæl med ord, hvad de gør. Nævn ikke denne oplysning."
)
# Det, talegenkendelsen finder på, når der kun er støj. Hele teksten skal passe, ellers er det noget, der blev sagt.
_NOISE = re.compile(
    r"\W*(?:"
    r"(?i:(?:danske?\s+)?(?:under)?tekst(?:er|et|ning)\s+(?:er\s+lavet\s+)?(?:af|ved))(?:[\s,:&]+(?:[A-ZÆØÅ\d][\w.-]*|og|for))+"
    r"|(?i:scandinavian text(?:\s+service)?(?:\s+\d{4})?)"
    r"|(?i:(?:www\.)?(?:btistudios(?:\.com)?|amara\.org(?:-fællesskabet)?))"
    r"|(?i:tak (?:fordi|for at) .{0,12}(?:så|ser|se) med)"
    r")?\W*")


def heard(text: str) -> str:
    """Det sagte, eller tomt, når det kun var støj."""
    text = text.strip()
    if _NOISE.fullmatch(text) or (len(text) > 12 and WHISPER_INITIAL_PROMPT.startswith(text.rstrip(".…"))):
        return ""
    return text
