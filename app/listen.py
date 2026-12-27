"""Tale til tekst hos Google eller OpenAI, når der er sat en nøgle ind. Ellers, og når de ikke svarer, skriver hubben selv.

Nøglerne ligger kun på hubben (0600) og bliver aldrig sendt tilbage til browseren."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import struct
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import filer
from app.auth import get_current_user
from app.voice_manager import WHISPER_INITIAL_PROMPT

router = APIRouter()
FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "listen.json"
GOOGLE = os.environ.get("AI_HUB_GEMINI_URL", "https://generativelanguage.googleapis.com").rstrip("/") + "/v1beta/interactions"
OPENAI = os.environ.get("AI_HUB_OPENAI_URL", "https://api.openai.com").rstrip("/") + "/v1/audio/transcriptions"
OPENAI_MODEL = (os.environ.get("AI_HUB_OPENAI_TRANSCRIBE_MODEL") or "").strip() or "gpt-transcribe"
NAMES = {"gemini": "Google", "openai": "OpenAI"}
KINDS = {".wav": "audio/wav", ".mp3": "audio/mp3", ".mp4": "audio/mp4", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".webm": "audio/webm"}
_wait = 0.0  # efter en fejl skriver hubben selv et stykke tid


class Trouble(Exception):
    def __init__(self, status: int, text: str, cooldown: int = 20) -> None:
        super().__init__(text)
        self.status, self.text, self.cooldown = status, text, cooldown


def _read() -> dict[str, Any]:
    saved = filer.peek(FILE, {})
    keys = saved.get("keys")
    return {"engine": saved.get("engine") or "hub", "words": str(saved.get("words") or ""), "keys": keys if isinstance(keys, dict) else {}}


def _write(saved: dict[str, Any]) -> None:
    filer.write(FILE, saved)


def words(saved: dict[str, Any] | None = None) -> list[str]:
    """Navne og ord, som er svære at gætte."""
    return [w for w in (x.strip() for x in re.split(r"[,;\n]", (saved or _read())["words"])) if w][:200]


def ready() -> bool:
    saved = _read()
    return bool(saved["keys"].get(saved["engine"])) and time.monotonic() >= _wait


def _error_detail(body: str) -> str:
    try:
        parsed = json.loads(body)
        err = parsed.get("error") if isinstance(parsed, dict) else None
        msg = err.get("message") if isinstance(err, dict) else None
        if isinstance(msg, str) and msg.strip():
            return msg.strip()[:180]
    except (ValueError, TypeError, AttributeError):
        pass
    return ""


def _why(engine: str, code: int, body: str) -> Trouble:
    name = NAMES[engine]
    if code in (401, 403) or "API_KEY" in body or "API key" in body:
        return Trouble(409, f"{name} godtager ikke nøglen. Lav en ny, og sæt den ind igen.", cooldown=300)
    if code == 429:
        return Trouble(
            429,
            "OpenAI siger, at der ikke er penge på kontoen, eller at grænsen er nået." if engine == "openai" else "Google siger, at grænsen er nået for nu.",
            cooldown=60,
        )
    if 400 <= code < 500:
        detail = _error_detail(body)
        msg = f"{name} kunne ikke behandle lydfilen ({code}): {detail}" if detail else f"{name} kunne ikke behandle lydfilen ({code})."
        return Trouble(400, msg, cooldown=0)
    return Trouble(502, f"{name} svarede ikke rigtigt. Prøv igen om lidt.", cooldown=20)


async def _ask(engine: str, key: str, sound: bytes, ext: str, known: list[str]) -> str:
    known = [w.strip(" .") for w in WHISPER_INITIAL_PROMPT.split(",") if w.strip(" .")] + [w.strip() for w in known if w.strip()]
    known = list(dict.fromkeys(known))
    kind = KINDS.get(ext, "audio/wav")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=4)) as client:
            if engine == "gemini":
                res = await client.post(GOOGLE, headers={"x-goog-api-key": key}, json={
                    "model": "gemini-transcribe-1",
                    "input": [{"type": "audio", "data": base64.b64encode(sound).decode(), "mime_type": kind}],
                    "generation_config": {"transcription_config": {"language_codes": ["da-DK"], "custom_vocabulary": known}},
                    "store": False,  # ellers gemmer Google optagelsen
                })
            else:
                openai_data: dict[str, Any] = {"model": OPENAI_MODEL}
                if OPENAI_MODEL == "gpt-transcribe":  # den nye model har flere sprog og stikord i stedet for language og prompt
                    openai_data |= {"languages[]": ["da"], "keywords[]": known}
                else:
                    openai_data |= {"language": "da", "prompt": ", ".join(known)[:800]}
                res = await client.post(
                    OPENAI,
                    headers={"Authorization": f"Bearer {key}"},
                    files={"file": (f"tale{ext}", sound, kind)},
                    data=openai_data,
                )
        if res.status_code != 200:
            raise _why(engine, res.status_code, res.text[:4000])
        got = res.json()
        if engine == "openai":
            return str(got["text"]).strip()
        return "".join(str(part.get("text") or "") for step in got["steps"] if step.get("type") != "user_input"
                       for part in step.get("content") or [] if part.get("type") == "text").strip()
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"[AI-CLI-Hub] Tale hos {NAMES[engine]} fejlede: {type(exc).__name__}", flush=True)
        raise Trouble(502, f"Der er ingen forbindelse til {NAMES[engine]} lige nu.", cooldown=20) from None


async def write(sound: bytes, name: str) -> str | None:
    """Det sagte, eller None, når hubben selv skal skrive det."""
    global _wait
    if not ready():
        return None
    saved = _read()
    try:
        async with asyncio.timeout(8):
            return await _ask(saved["engine"], saved["keys"][saved["engine"]], sound, Path(name).suffix.lower() or ".webm", words(saved)) or None
    except TimeoutError:
        _wait = time.monotonic() + 20
        return None
    except Trouble as exc:
        print(f"[AI-CLI-Hub] Hubben skriver selv: {exc.text}", flush=True)
        if exc.cooldown > 0:
            _wait = time.monotonic() + exc.cooldown
        return None


class ListenBody(BaseModel):
    engine: Literal["hub", "gemini", "openai"] | None = None
    key: str | None = Field(None, max_length=300)
    words: str | None = Field(None, max_length=4000)


def _status() -> dict[str, Any]:
    saved = _read()
    return {"engine": saved["engine"] if saved["keys"].get(saved["engine"]) else "hub", "set": [e for e in NAMES if saved["keys"].get(e)], "words": saved["words"]}


@router.get("/api/listen")
async def api_listen(_user: str = Depends(get_current_user)):
    return _status()


@router.put("/api/listen")
async def api_listen_set(body: ListenBody, _user: str = Depends(get_current_user)):
    global _wait
    key = (body.key or "").strip()
    if key:
        if body.engine not in NAMES or not re.fullmatch(r"[\w.-]{20,300}", key):
            raise HTTPException(status_code=400, detail="Det ligner ikke en nøgle. Kopiér hele nøglen, og prøv igen.")
        try:  # nøglen skal virke, før den bliver gemt
            await _ask(body.engine, key, struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 32036, b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", 32000) + bytes(32000), ".wav", [])
        except Trouble as exc:
            raise HTTPException(status_code=exc.status, detail=exc.text) from None
    saved = _read()
    if key:
        saved["keys"][body.engine] = key
    if body.engine:
        if body.engine in NAMES and not saved["keys"].get(body.engine):
            raise HTTPException(status_code=409, detail="Der mangler en nøgle.")
        saved["engine"] = body.engine
    if body.words is not None:
        saved["words"] = body.words.strip()
    _write(saved)
    _wait = 0
    return _status()


@router.delete("/api/listen/{engine}")
async def api_listen_forget(engine: Literal["gemini", "openai"], _user: str = Depends(get_current_user)):
    saved = _read()
    saved["keys"].pop(engine, None)
    if saved["engine"] == engine:
        saved["engine"] = "hub"
    _write(saved)
    return _status()
