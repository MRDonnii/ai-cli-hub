from __future__ import annotations

import gc
import itertools
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
MODEL_CACHE_DIR = Path(os.environ.get("AI_HUB_WHISPER_CACHE") or DATA_DIR / "whisper-models")
WHISPER_MODEL_NAME = os.environ.get("AI_HUB_WHISPER_MODEL", "large-v3-turbo")
WHISPER_FALLBACK_MODEL = os.environ.get("AI_HUB_WHISPER_FALLBACK_MODEL", "small")
WHISPER_INITIAL_PROMPT = os.environ.get(
    "AI_HUB_WHISPER_PROMPT",
    "AI CLI Hub, Claude, Codex, Antigravity, Home Assistant, Unraid, Tailscale, Docker, GitHub, Mac, Apple Silicon, Windows, Whisper, Zigbee, HACS.",
)
VRAM_LARGE_MIN_MB = 1900
VRAM_UPGRADE_MIN_MB = 2200

_MODEL: Any = None
_ACTIVE_DEVICE = "unloaded"
_ACTIVE_MODEL: str | None = None
_ACTIVE_COMPUTE: str | None = None
_LAST_ERROR = ""
_MODEL_LOCK = threading.Lock()
_RETRYING = False
_STOP_RETRY = threading.Event()


def _cpu_threads() -> int:
    return min(6, max(2, (os.cpu_count() or 4) // 4))


def _query_vram() -> tuple[int | None, int | None]:
    """Returnér (ledig_mb, total_mb) fra nvidia-smi, eller (None, None) hvis utilgængelig."""
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if res.returncode != 0:
            return None, None
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                return int(float(parts[0])), int(float(parts[1]))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None, None


def _free_memory() -> None:
    """Kaldes, når den sidste henvisning til en model er sluppet. Ellers bliver hukommelsen på grafikkortet ved med at være optaget."""
    gc.collect()


def _detect_cuda_available() -> bool:
    forced = (os.environ.get("AI_HUB_WHISPER_DEVICE") or "auto").strip().lower()
    if forced == "cpu":
        return False
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


def _load(device: str, compute: str, model_name: str = WHISPER_MODEL_NAME):
    if device == "cpu":
        os.environ.setdefault("OMP_NUM_THREADS", "4")
        os.environ.setdefault("ORT_NUM_THREADS", "4")
    from faster_whisper import WhisperModel

    MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    threads = _cpu_threads()
    return WhisperModel(model_name, device=device, compute_type=compute, cpu_threads=threads, download_root=str(MODEL_CACHE_DIR))


def _try_load_gpu_model(model_name: str, computes: tuple[str, ...]) -> tuple[Any, str] | None:
    global _LAST_ERROR
    import numpy as np

    for compute in computes:
        model = None
        try:
            model = _load("cuda", compute, model_name=model_name)
            # Fejl i kortets programmer viser sig først, når der regnes.
            list(model.transcribe(np.zeros(16000, dtype=np.float32), language="da", beam_size=1)[0])
            return model, compute
        except Exception as exc:
            _LAST_ERROR = str(exc) or type(exc).__name__
            print(f"[AI-CLI-Hub] Tale på grafikkortet ({model_name}/{compute}) kom ikke i gang: {exc}", flush=True)
        model = None  # uden for except: fejlens spor holder ellers fast i modellen
        _free_memory()
    return None


def _load_gpu(allow_large: bool = True, allow_small: bool = True) -> tuple[Any, str, str] | None:
    """Grafikkortet kan være optaget af noget andet. Prøv først evt. halv precision, derefter den hurtige small-model på GPU."""
    free_mb, _ = _query_vram()
    preferred = (os.environ.get("AI_HUB_WHISPER_COMPUTE") or "float16").strip() or "float16"
    computes = tuple(dict.fromkeys((preferred, "int8_float16")))

    if allow_large:
        skip_large = (
            WHISPER_FALLBACK_MODEL
            and WHISPER_MODEL_NAME != WHISPER_FALLBACK_MODEL
            and free_mb is not None
            and free_mb < VRAM_LARGE_MIN_MB
        )
        if skip_large:
            print(
                f"[AI-CLI-Hub] Kun {free_mb} MiB fri VRAM (< {VRAM_LARGE_MIN_MB} MiB) til {WHISPER_MODEL_NAME}; vælger {WHISPER_FALLBACK_MODEL} på grafikkortet.",
                flush=True,
            )
        else:
            if loaded := _try_load_gpu_model(WHISPER_MODEL_NAME, computes):
                return loaded[0], WHISPER_MODEL_NAME, loaded[1]

    if allow_small and WHISPER_FALLBACK_MODEL and (WHISPER_FALLBACK_MODEL != WHISPER_MODEL_NAME or not allow_large):
        if loaded := _try_load_gpu_model(WHISPER_FALLBACK_MODEL, ("float16", "int8_float16")):
            return loaded[0], WHISPER_FALLBACK_MODEL, loaded[1]

    return None


def _use(model: Any, device: str, model_name: str = WHISPER_MODEL_NAME, compute_type: str = "") -> None:
    global _MODEL, _ACTIVE_DEVICE, _ACTIVE_MODEL, _ACTIVE_COMPUTE, _LAST_ERROR
    old = _MODEL
    _MODEL = model
    _ACTIVE_DEVICE = device
    _ACTIVE_MODEL = model_name
    _ACTIVE_COMPUTE = compute_type
    _LAST_ERROR = ""
    if old is not None and old is not model:
        old = None
        _free_memory()
    print(
        f"[AI-CLI-Hub] Tale skrives ud på {'grafikkortet' if device == 'cuda' else 'processoren'} ({model_name}/{compute_type})",
        flush=True,
    )


def _start_retry_locked() -> None:
    global _RETRYING
    if _RETRYING or not _detect_cuda_available():
        return
    _STOP_RETRY.clear()
    _RETRYING = True
    threading.Thread(target=_back_to_gpu, daemon=True).start()


def stop_retry() -> None:
    """Stopper baggrundstråden, der forsøger at vende tilbage til grafikkortet."""
    global _RETRYING
    _STOP_RETRY.set()
    with _MODEL_LOCK:
        _RETRYING = False


def _back_to_gpu() -> None:
    """Processoren er mange gange langsommere, så der skiftes tilbage, så snart grafikkortet kan bruges."""
    global _RETRYING
    cpu_waits = itertools.chain((10, 20, 40, 60, 120), itertools.repeat(300))
    while True:
        with _MODEL_LOCK:
            if _STOP_RETRY.is_set() or not _detect_cuda_available():
                _RETRYING = False
                return
            active_device = _ACTIVE_DEVICE
            active_model = _ACTIVE_MODEL

        if active_device == "cuda" and active_model == WHISPER_MODEL_NAME:
            with _MODEL_LOCK:
                _RETRYING = False
            return

        if active_device == "cuda":
            # Kører allerede på GPU small: vent længere og opgradér kun, når der er god plads i VRAM.
            if _STOP_RETRY.wait(300):
                with _MODEL_LOCK:
                    _RETRYING = False
                return
            free_mb, _ = _query_vram()
            if free_mb is None or free_mb < VRAM_UPGRADE_MIN_MB:
                continue
            loaded = _load_gpu(allow_large=True, allow_small=False)
        else:
            wait = next(cpu_waits)
            if _STOP_RETRY.wait(wait):
                with _MODEL_LOCK:
                    _RETRYING = False
                return
            loaded = _load_gpu(allow_large=True, allow_small=True)

        if not loaded:
            continue
        model, model_name, compute = loaded
        with _MODEL_LOCK:
            if _STOP_RETRY.is_set() or (_ACTIVE_DEVICE == "cuda" and _ACTIVE_MODEL == WHISPER_MODEL_NAME):
                loaded = model = None
                _free_memory()
                _RETRYING = False
                return
            if _ACTIVE_DEVICE == "cuda" and _ACTIVE_MODEL == model_name:
                loaded = model = None
                _free_memory()
                continue
            _use(model, "cuda", model_name, compute)
            if model_name == WHISPER_MODEL_NAME:
                _RETRYING = False
                return


def _use_cpu() -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("ORT_NUM_THREADS", "4")
    _use(_load("cpu", "int8", model_name=WHISPER_MODEL_NAME), "cpu", WHISPER_MODEL_NAME, "int8")
    _start_retry_locked()


def _get_model() -> tuple[Any, str]:
    with _MODEL_LOCK:
        if _MODEL is None:
            loaded = _load_gpu() if _detect_cuda_available() else None
            if loaded:
                model, model_name, compute = loaded
                _use(model, "cuda", model_name, compute)
                if model_name != WHISPER_MODEL_NAME:
                    _start_retry_locked()
            else:
                _use_cpu()
        return _MODEL, _ACTIVE_DEVICE


def status() -> dict[str, Any]:
    """Returnerer aktuel model-, enheds- og VRAM-status uden at indlæse en model."""
    free_mb, total_mb = _query_vram()
    with _MODEL_LOCK:
        loaded = _MODEL is not None
        return {
            "device": _ACTIVE_DEVICE if loaded else "unloaded",
            "model": _ACTIVE_MODEL if loaded else None,
            "compute_type": _ACTIVE_COMPUTE if loaded else None,
            "vram_free_mb": free_mb,
            "vram_total_mb": total_mb,
            "loaded": loaded,
            "error": _LAST_ERROR,
        }


def _transcribe_once(model: Any, device: str, sound: str, lang: str | None, prompt: str | None) -> tuple[str, Any, str]:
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


def _write_down(sound: str, lang: str | None, prompt: str | None) -> tuple[str, Any, str]:
    global _MODEL, _ACTIVE_DEVICE, _ACTIVE_MODEL, _ACTIVE_COMPUTE, _LAST_ERROR
    model, device = _get_model()
    try:
        return _transcribe_once(model, device, sound, lang, prompt)
    except RuntimeError as exc:
        if device != "cuda":
            raise
        print(f"[AI-CLI-Hub] Grafikkortet svigtede midt i tale: {exc}", flush=True)
        failed = str(exc) or type(exc).__name__
    with _MODEL_LOCK:
        if _MODEL is model:
            _LAST_ERROR = failed
            was_large = _ACTIVE_MODEL != WHISPER_FALLBACK_MODEL
            model = _MODEL = None
            _ACTIVE_DEVICE, _ACTIVE_MODEL, _ACTIVE_COMPUTE = "unloaded", None, None
            _free_memory()
            loaded = _load_gpu(allow_large=False, allow_small=True) if was_large and _detect_cuda_available() else None
            if loaded:
                _use(loaded[0], "cuda", loaded[1], loaded[2])
                _start_retry_locked()
            else:
                _use_cpu()
    return _write_down(sound, lang, prompt)  # svigter den lille også, ender det på processoren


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
        with _MODEL_LOCK:
            model_name = _ACTIVE_MODEL or WHISPER_MODEL_NAME
        return {
            "text": text,
            "language": getattr(info, "language", lang or "da"),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "device": device,
            "model": model_name,
        }
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass
