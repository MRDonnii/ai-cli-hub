"""Letvægts, thread-safe sikkerheds-auditlog i DATA_DIR/logs/security.jsonl.

Logger aldrig adgangskoder, tokens, nøgler eller cookies.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
LOG_FILE = DATA_DIR / "logs" / "security.jsonl"
MAX_BYTES = 2 * 1024 * 1024  # 2 MB
KEEP_LINES = 1500

_lock = threading.Lock()
_seen: dict[tuple[str, str, str], float] = {}  # hvornår en hændelse, der kan gentages i det uendelige, sidst blev skrevet
_REDACT_KEY = re.compile(
    r"(?i)(pass(word|wd)?|secret|token|cookie|authorization|api[_-]?key|private[_-]?key|"
    r"session|credential|bearer|vapid|csrf|nonce|hash|salt|proxy[_-]?secret)"
)
_SECRET_VAL = re.compile(
    r"(?i)(bearer\s+\S+|"
    r"(?:password|passwd|secret|token|cookie|api[_-]?key)\s*[:=]\s*\S+|"
    r"\b(?:sk|pk|ghp|gho|ghu|ghs|glpat|xox[abp]|tskey|npm)_[A-Za-z0-9_-]{8,}|"
    r"\bsk-[A-Za-z0-9_-]{12,}|"
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\S*)"
)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_text(value: Any, limit: int = 200) -> str:
    text = _CONTROL_RE.sub(" ", str(value or "")).strip()
    text = _SECRET_VAL.sub("[redacted]", text)
    return text[:limit]


def _sanitize(value: Any, depth: int = 0) -> Any:
    if depth >= 4:
        return "[truncated]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _clean_text(value, 300)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= 40:
                break
            key = _clean_text(k, 80)
            out[key] = "[redacted]" if _REDACT_KEY.search(key) else _sanitize(v, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [_sanitize(item, depth + 1) for item in list(value)[:30]]
    return _clean_text(value, 160)


def _often(key: tuple[str, str, str], every: float) -> bool:
    """Skrevet for nylig? Ellers kunne en fremmed skrive hele loggen fuld og skubbe det vigtige ud."""
    now = time.monotonic()
    with _lock:
        if now - _seen.get(key, -1e9) < every:
            return True
        if len(_seen) >= 500:  # mange afsendere på én gang: behold de nyeste
            for old in sorted(_seen, key=lambda k: _seen[k])[:250]:
                _seen.pop(old, None)
        _seen[key] = now
    return False


def _trim_locked(path: Path) -> None:
    try:
        if path.stat().st_size <= MAX_BYTES:
            return
        lines = path.read_bytes().splitlines()[-KEEP_LINES:]
        tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
                if lines:
                    fh.write(b"\n".join(lines) + b"\n")
                fh.flush()
                os.fsync(fh.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError:
        pass


def record(
    event: str,
    *,
    actor: str = "",
    ip: str = "",
    ok: bool = True,
    detail: dict[str, Any] | None = None,
    every: float = 0,
) -> None:
    """Skriver én sikkerhedshændelse som JSON-linje med rettigheder 0600.

    every: den samme hændelse fra den samme adresse skrives højst så tit (sekunder)."""
    if every and _often((str(event), str(ip), str((detail or {}).get("reason") or "")), every):
        return
    entry: dict[str, Any] = {
        "ts": int(time.time()),
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "event": _clean_text(event, 80),
        "actor": _clean_text(actor, 120),
        "ip": _clean_text(ip, 80),
        "ok": bool(ok),
    }
    if detail:
        entry["detail"] = _sanitize(detail)
    raw = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8", errors="replace")

    path = LOG_FILE
    with _lock:
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock_path = path.with_name(f"{path.name}.lock")
            with open(os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600), "a") as lock_fh:
                fcntl.flock(lock_fh, fcntl.LOCK_EX)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, "ab") as fh:
                    fh.write(raw)
                    fh.flush()
                _trim_locked(path)
        except OSError:
            pass


def recent(limit: int = 100) -> list[dict[str, Any]]:
    """Returnerer de seneste sikkerhedshændelser (nyeste først)."""
    try:
        cap = int(limit)
    except (TypeError, ValueError):
        cap = 100
    if cap <= 0:
        return []
    cap = min(cap, 1000)

    path = LOG_FILE
    with _lock:
        try:
            raw_lines = path.read_bytes().splitlines()
        except OSError:
            return []

    out: list[dict[str, Any]] = []
    for raw in reversed(raw_lines):
        if len(out) >= cap:
            break
        try:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(parsed, dict):
            out.append(parsed)
    return out
