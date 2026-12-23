from __future__ import annotations

import itertools
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
MODEL_CACHE_DIR = DATA_DIR / "whisper-models"
WHISPER_MODEL_NAME = os.environ.get("AI_HUB_WHISPER_MODEL", "large-v3-turbo")
WHISPER_INITIAL_PROMPT = os.environ.get(
    "AI_HUB_WHISPER_PROMPT",
    "AI CLI Hub, Claude, Codex, Antigravity, Home Assistant, Unraid, Tailscale, Docker, GitHub, Mac, Apple Silicon, Windows, Whisper, Zigbee, HACS.",
)

_MODEL = None
_ACTIVE_DEVICE = "cpu"
_MODEL_LOCK = threading.Lock()
_RETRYING = False


def _detect_cuda_available() -> bool:
    forced = (os.environ.get("AI_HUB_WHISPER_DEVICE") or "auto").strip().lower()
    if forced == "cpu":
        return False
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


def _load(device: str, compute: str):
    from faster_whisper import WhisperModel

    MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    threads = min(12, max(4, (os.cpu_count() or 4) // 2))
    return WhisperModel(WHISPER_MODEL_NAME, device=device, compute_type=compute, cpu_threads=threads, download_root=str(MODEL_CACHE_DIR))


def _load_gpu():
    """Grafikkortet kan være optaget af noget andet. Så prøves en udgave, der fylder det halve."""
    import numpy as np

    for compute in dict.fromkeys((os.environ.get("AI_HUB_WHISPER_COMPUTE", "float16"), "int8_float16")):
        try:
            model = _load("cuda", compute)
            # Fejl i kortets programmer viser sig først, når der regnes.
            list(model.transcribe(np.zeros(16000, dtype=np.float32), language="da", beam_size=1)[0])
            return model
        except Exception as exc:
            print(f"[AI-CLI-Hub] Tale på grafikkortet ({compute}) kom ikke i gang: {exc}", flush=True)
    return None


def _use(model: Any, device: str) -> None:
    global _MODEL, _ACTIVE_DEVICE
    _MODEL, _ACTIVE_DEVICE = model, device
    print(f"[AI-CLI-Hub] Tale skrives ud på {'grafikkortet' if device == 'cuda' else 'processoren'}", flush=True)


def _back_to_gpu() -> None:
    """Processoren er mange gange langsommere, så der skiftes tilbage, så snart grafikkortet kan bruges."""
    global _RETRYING
    for wait in itertools.chain((10, 20, 40, 60, 120), itertools.repeat(300)):
        time.sleep(wait)
        model = _load_gpu()
        if model:
            with _MODEL_LOCK:
                _RETRYING = False
                _use(model, "cuda")
            return


def _use_cpu() -> None:
    global _RETRYING
    _use(_load("cpu", "int8"), "cpu")
    if not _RETRYING and _detect_cuda_available():
        _RETRYING = True
        threading.Thread(target=_back_to_gpu, daemon=True).start()


def _get_model() -> tuple[Any, str]:
    with _MODEL_LOCK:
        if _MODEL is None:
            model = _load_gpu() if _detect_cuda_available() else None
            if model:
                _use(model, "cuda")
            else:
                _use_cpu()
        return _MODEL, _ACTIVE_DEVICE


def _write_down(sound: str, lang: str | None, prompt: str | None) -> tuple[str, Any, str]:
    model, device = _get_model()
    try:
        segments, info = model.transcribe(
            sound,
            language=lang,
            initial_prompt=prompt,
            vad_filter=True,
            vad_parameters={"threshold": 0.2, "min_speech_duration_ms": 50, "min_silence_duration_ms": 700, "speech_pad_ms": 500},
            beam_size=5 if device == "cuda" else 2,
            condition_on_previous_text=True,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip()).strip(), info, device
    except RuntimeError as exc:
        if device != "cuda":
            raise
        print(f"[AI-CLI-Hub] Grafikkortet svigtede midt i tale: {exc}", flush=True)
        with _MODEL_LOCK:
            if _MODEL is model:
                _use_cpu()
        return _write_down(sound, lang, prompt)


def prewarm_whisper_model() -> None:
    try:
        _get_model()
    except Exception:
        pass


def transcribe_audio_bytes(data: bytes, filename: str = "voice.webm", language: str = "da", before: str = "", words: list[str] | None = None) -> dict[str, Any]:
    """before: det, der blev sagt lige inden, så sætningen fortsætter i stedet for at begynde forfra."""
    if not data:
        raise ValueError("Tom lydfil")
    ext = Path(filename).suffix.lower()
    if ext not in (".webm", ".ogg", ".mp4", ".m4a", ".wav", ".mp3", ".mpeg"):
        ext = ".webm"
    lang = (language or "da").strip().lower() or None
    if lang == "auto":
        lang = None
    known = WHISPER_INITIAL_PROMPT if lang == "da" else ""
    if own := ", ".join(words or [])[:300]:  # der er kun plads til lidt
        known = f"{known} {own}.".strip()
    prompt = " ".join(filter(None, (known, before.strip()))) or None

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="aihub-voice-", suffix=ext, delete=False) as tf:
            tmp_path = tf.name  # kendes før der skrives, så filen også ryddes op, når disken er fuld
            tf.write(data)
        text, info, device = _write_down(tmp_path, lang, prompt)
        return {
            "text": text,
            "language": getattr(info, "language", lang or "da"),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "device": device,
            "model": WHISPER_MODEL_NAME,
        }
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass
