from __future__ import annotations

import os
import tempfile
import threading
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


def _detect_cuda_available() -> bool:
    forced = (os.environ.get("AI_HUB_WHISPER_DEVICE") or "auto").strip().lower()
    if forced == "cpu":
        return False
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


def _get_model():
    global _MODEL, _ACTIVE_DEVICE
    if _MODEL is not None:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None:
            return _MODEL
        from faster_whisper import WhisperModel

        MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if _detect_cuda_available():
            try:
                _MODEL = WhisperModel(
                    WHISPER_MODEL_NAME,
                    device="cuda",
                    compute_type=os.environ.get("AI_HUB_WHISPER_COMPUTE", "float16"),
                    download_root=str(MODEL_CACHE_DIR),
                )
                _ACTIVE_DEVICE = "cuda"
                return _MODEL
            except Exception:
                pass

        threads = min(12, max(4, (os.cpu_count() or 4) // 2))
        _MODEL = WhisperModel(
            WHISPER_MODEL_NAME,
            device="cpu",
            compute_type="int8",
            cpu_threads=threads,
            download_root=str(MODEL_CACHE_DIR),
        )
        _ACTIVE_DEVICE = "cpu"
        return _MODEL


def prewarm_whisper_model() -> None:
    try:
        _get_model()
    except Exception:
        pass


def transcribe_audio_bytes(data: bytes, filename: str = "voice.webm", language: str = "da") -> dict[str, Any]:
    if not data:
        raise ValueError("Tom lydfil")
    ext = Path(filename).suffix.lower()
    if ext not in (".webm", ".ogg", ".mp4", ".m4a", ".wav", ".mp3", ".mpeg"):
        ext = ".webm"

    model = _get_model()
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="aihub-voice-", suffix=ext, delete=False) as tf:
            tmp_path = tf.name  # kendes før der skrives, så filen også ryddes op, når disken er fuld
            tf.write(data)

        lang = (language or "da").strip().lower() or None
        if lang == "auto":
            lang = None

        segments, info = model.transcribe(
            tmp_path,
            language=lang,
            initial_prompt=WHISPER_INITIAL_PROMPT if lang == "da" else None,
            vad_filter=True,
            vad_parameters={
                "threshold": 0.2,
                "min_speech_duration_ms": 50,
                "min_silence_duration_ms": 700,
                "speech_pad_ms": 500,
            },
            beam_size=5 if _ACTIVE_DEVICE == "cuda" else 2,
            condition_on_previous_text=True,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip()).strip()
        return {
            "text": text,
            "language": getattr(info, "language", lang or "da"),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "device": _ACTIVE_DEVICE,
            "model": WHISPER_MODEL_NAME,
        }
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass
