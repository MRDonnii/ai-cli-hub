"""Sikkerhedskopi af det, der ikke kan genskabes i hubbens datamappe.

Eksporten strømmer filen ud undervejs uden at samle hele arkivet i hukommelsen og læser hver
samtale under CHAT_LOCK, så en samtale der skrives i imens aldrig bliver halv. Indlæsning
behandler filen som data udefra: ingen stier ud af mappen, ingen lænker eller enheder, loft over
udpakket størrelse og kun kendte filnavne.
"""
from __future__ import annotations

import asyncio
import contextlib
import gzip
import hashlib
import io
import json
import os
import queue
import re
import secrets
import shutil
import stat
import struct
import tarfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import accounts, auth, chat_manager, filer, guests, prefs, secret_env, security_log, skills_manager
from app.auth import get_current_user
from app.self_update import APP_VERSION

router = APIRouter()

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
META_FILE = DATA_DIR / "backup.json"
BACKUPS_DIR = DATA_DIR / "backups"
STAGING_DIR = BACKUPS_DIR / ".staging"

# Krypteringsformat: header (magic + salt + base_nonce), derefter 64 KB AES-256-GCM-blokke.
_MAGIC = b"AIHUBBAK1"
_SALT_LEN = 16
_BASE_NONCE_LEN = 8
_CHUNK_SIZE = 64 * 1024
_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_MIN_PASSWORD = 8

# Faste grænser for indlæsning af filer udefra.
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
MAX_UNPACKED_BYTES = 1024 * 1024 * 1024
MAX_SINGLE_FILE = 100 * 1024 * 1024
MAX_FILES = 20_000
STAGE_TTL = 1800
MAX_STAGED = 5

# Filer og mapper i /data, der kan genskabes, eller som kun er drift, cache, log eller låse.
EXCLUDED_TOP: frozenset[str] = frozenset({
    "vendor",
    "whisper-models",
    "releases",
    "proeverum",
    "logs",
    "downloads",
    "backups",
    "testmaskiner",
    "vm-locks",
    "vm-use",
    "vm-install.lock",
    "puls",
    "rollout.txt",
    "self_update.json",
    "models.json",
    "gallery.json",
    "pictures",
    "udbyder",
    "chatgpt-chat.md",
    "backup.json",
    "reserve.json",
    "reserve-told.json",
    "reserve-gemt",
    "agent-bevis",
    "usb-lov.json",
    "gaesterum",
    "hukommelse.json",
    "usage_last.json",
})
EXCLUDED_PREFIXES = ("gemini-chat", "gaest-codex", "remote_cli", ".ts-", ".agent-bevis")
EXCLUDED_SUFFIXES = (".lock", ".tmp", ".ny", ".kladde", ".pid", ".sock", ".broken", ".bak", ".tgz")

# Udtrykkelig liste over filer og mapper med adgangskoder, nøgler og logins.
SECRET_FILES: frozenset[str] = frozenset({
    "auth.json",
    "guests.json",
    "browsers.json",
    "listen.json",
    "push_vapid.pem",
    "push.json",
    "vm-key",
    "vm-key.pub",
})
SECRET_DIRS: frozenset[str] = frozenset({
    "machine-secrets",
    ".tailscale_state",
})
SECRET_NAME_RE = re.compile(r"(secret|key|\.pem|auth|token)", re.IGNORECASE)

# Kendte ikke-hemmelige filer og mapper i /data. Bruges som stram liste ved indlæsning.
KNOWN_FILES: frozenset[str] = frozenset({
    "chat_projects.json",
    "prefs.json",
    "display.json",
    "links.json",
    "browser-log.json",
    "import_status.json",
    "hub-addresses.json",
    "welcome.json",
    "skills.json",
    "schedules.json",
    "husk.json",
    "reset_plans.json",
    "account_names.json",
    "accounts.json",
    "machines.json",
    "container-looks.json",
    "app_sync.json",
    "claude_titles.json",
    "sync_hidden.json",
    "ollama.json",
    "tailscale.json",
    "rc_state.json",
    "sessions.json",
    "vm-state.json",
    "vm-settings.json",
    "vm-known-hosts",
})
KNOWN_DIRS: frozenset[str] = frozenset({
    "chats",
    "uploads",
    "container-icons",
    "changes",
})

_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,159}$")
_CHANGE_RE = re.compile(r"\d{6}-[0-9a-f]{12}\.json\.gz")  # som changes._file
_SECRET_SUB_RE = re.compile(r"^[a-zA-Z0-9._-]{1,120}$")
_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")

_RESTORE_LOCK = threading.Lock()
_META_LOCK = threading.Lock()


class BadArchiveError(Exception):
    """Fejl i en indsendt sikkerhedskopi, med tekst klar til brugeren."""


class WrongPasswordError(BadArchiveError):
    """Koden passer ikke til den låste kopi."""


# --- Adgangskontrol ---

def _only_owner(request: Request, user: str = Depends(get_current_user)) -> str:
    # Kun hubbens ejer: aldrig en gæst, aldrig browser-udvidelsen og aldrig en agent uden ejer-login.
    if guests.current(request) or user == "guest":
        raise HTTPException(status_code=403, detail="Kun hubbens ejer må bruge sikkerhedskopi.")
    if request.headers.get("x-ai-hub-browser"):
        raise HTTPException(status_code=403, detail="Kun hubbens ejer må bruge sikkerhedskopi.")
    if not auth._own_page(request.headers):
        raise HTTPException(status_code=403, detail="Kaldet blev afvist.")
    return user


# --- Regler for hvilke filer der hører hjemme hvor ---

def _is_excluded(parts: tuple[str, ...]) -> bool:
    if not parts:
        return True
    top = parts[0]
    if top in EXCLUDED_TOP or any(top.startswith(p) for p in EXCLUDED_PREFIXES):
        return True
    for part in parts:
        if ".ødelagt-" in part or ".bak" in part or any(part.endswith(s) for s in EXCLUDED_SUFFIXES):
            return True
    return False


def _is_secret(parts: tuple[str, ...]) -> bool:
    if not parts:
        return False
    top = parts[0]
    if top in SECRET_FILES or top in SECRET_DIRS:
        return True
    if top in ("uploads", "changes", "container-icons"):  # brugerens egne filer må hedde, hvad de vil
        return False
    return any(SECRET_NAME_RE.search(part) for part in parts)


def _normalize_tar_path(raw: str) -> tuple[str, tuple[str, ...]]:
    """Renser en sti fra et arkiv og afviser alt, der prøver at komme ud af datamappen."""
    if not raw or "\x00" in raw or "\\" in raw:
        raise BadArchiveError("Filen indeholder ugyldige stier og kan ikke bruges.")
    if raw.startswith("/"):
        raise BadArchiveError("Filen indeholder ugyldige stier og kan ikke bruges.")
    cleaned = raw
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.rstrip("/")
    if not cleaned:
        return "", ()
    parts = tuple(cleaned.split("/"))
    if any(p in ("", ".", "..") for p in parts):
        raise BadArchiveError("Filen indeholder ugyldige stier og kan ikke bruges.")
    return cleaned, parts


def _is_allowed_restore_dir(parts: tuple[str, ...], allow_secrets: bool) -> bool:
    if not parts:
        return True
    top = parts[0]
    if top == "chats":
        return len(parts) == 1
    if top == "uploads":
        return len(parts) == 1 or (len(parts) == 2 and (parts[1] == "fra-appen" or bool(_ID_RE.fullmatch(parts[1]))))
    if top == "container-icons":
        return len(parts) == 1
    if top == "changes":
        return len(parts) == 1 or (len(parts) == 2 and bool(_ID_RE.fullmatch(parts[1])))
    if allow_secrets and top == "machine-secrets":
        return len(parts) == 1
    if allow_secrets and top == ".tailscale_state":
        return len(parts) <= 2 and all(_SECRET_SUB_RE.fullmatch(p) and ".." not in p for p in parts[1:])
    return False


def _is_allowed_restore_file(parts: tuple[str, ...], allow_secrets: bool) -> bool:
    if not parts:
        return False
    if len(parts) == 1:
        name = parts[0]
        if name == "manifest.json" or name in KNOWN_FILES:
            return True
        return allow_secrets and name in SECRET_FILES
    top = parts[0]
    if top == "chats":
        return len(parts) == 2 and parts[1].endswith(".json") and bool(_ID_RE.fullmatch(parts[1][:-5]))
    if top == "uploads":
        return (
            len(parts) == 3
            and (parts[1] == "fra-appen" or bool(_ID_RE.fullmatch(parts[1])))
            and bool(_SAFE_NAME_RE.fullmatch(parts[2]))
            and ".." not in parts[2]
        )
    if top == "container-icons":
        return len(parts) == 2 and bool(_SAFE_NAME_RE.fullmatch(parts[1])) and ".." not in parts[1]
    if top == "changes":
        return len(parts) == 2 and bool(_CHANGE_RE.fullmatch(parts[1]))
    if allow_secrets and top == "machine-secrets":
        return len(parts) == 2 and bool(_SECRET_SUB_RE.fullmatch(parts[1])) and ".." not in parts[1]
    if allow_secrets and top == ".tailscale_state":
        return 2 <= len(parts) <= 3 and all(_SECRET_SUB_RE.fullmatch(p) and ".." not in p for p in parts[1:])
    return False


# --- Oversigt over filer i /data til eksport ---

def _live_chat_ids() -> set[str]:
    chats_dir = DATA_DIR / "chats"
    if not chats_dir.is_dir():
        return set()
    ids: set[str] = set()
    try:
        for entry in os.scandir(chats_dir):
            if entry.is_file(follow_symlinks=False) and entry.name.endswith(".json"):
                cid = entry.name[:-5]
                if _ID_RE.fullmatch(cid):
                    ids.add(cid)
    except OSError:
        pass
    return ids


def _scan_files(include_secrets: bool) -> list[tuple[str, Path, int, bool]]:
    """Samler (relativ sti, fuld sti, størrelse, er_hemmelig) for alt der skal med i en kopi.

    Ukendte filer tages med, medmindre de er på listen over udeladte eller regnes som hemmelige,
    så nye datafiler i hubben ikke glemmes stiltiende.
    """
    if not DATA_DIR.exists():
        return []
    chat_ids = _live_chat_ids()
    found: list[tuple[str, Path, int, bool]] = []

    def walk(folder: Path, prefix: tuple[str, ...]) -> None:
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            name = entry.name
            parts = (*prefix, name)
            if _is_excluded(parts):
                continue
            secret = _is_secret(parts)
            if secret and not include_secrets:
                continue
            # Følg aldrig symlinks: kun rigtige filer og mapper inde i datamappen.
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            mode = st.st_mode
            if stat.S_ISLNK(mode):
                continue
            if stat.S_ISDIR(mode):
                # Under uploads tages kun mapper for samtaler, der stadig findes, samt billeder fra Claude-appen.
                if parts[0] == "uploads" and len(parts) == 2 and parts[1] != "fra-appen" and parts[1] not in chat_ids:
                    continue
                walk(Path(entry.path), parts)
            elif stat.S_ISREG(mode):
                if parts[0] == "chats":
                    if len(parts) != 2 or not name.endswith(".json") or not _ID_RE.fullmatch(name[:-5]):
                        continue
                if parts[0] == "uploads" and len(parts) < 3:
                    continue
                found.append(("/".join(parts), Path(entry.path), st.st_size, secret))

    walk(DATA_DIR, ())
    return found


def _read_meta() -> dict[str, Any]:
    try:
        data = json.loads(META_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_meta(meta: dict[str, Any]) -> None:
    with _META_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = META_FILE.with_name(f"backup.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(META_FILE)
        finally:
            tmp.unlink(missing_ok=True)


def _json_len(path: Path, key: str | None = None) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if key is not None:
        val = data.get(key) if isinstance(data, dict) else None
        return len(val) if isinstance(val, list) else 0
    return len(data) if isinstance(data, (list, dict)) else 0


def backup_info() -> dict[str, Any]:
    all_files = _scan_files(include_secrets=True)
    plain_bytes = sum(size for _, _, size, sec in all_files if not sec)
    secrets_bytes = sum(size for _, _, size, sec in all_files if sec)
    chat_count = sum(1 for rel, _, _, sec in all_files if not sec and rel.startswith("chats/"))
    upload_count = sum(1 for rel, _, _, sec in all_files if not sec and rel.startswith("uploads/"))
    meta = _read_meta()
    return {
        "last_backup_at": int(meta.get("last_backup_at") or 0),
        "estimated_bytes": plain_bytes,
        "estimated_secrets_bytes": secrets_bytes,
        "has_encryption": True,
        "hub_version": APP_VERSION,
        "counts": {
            "chats": chat_count,
            "projects": _json_len(DATA_DIR / "chat_projects.json"),
            "skills": _json_len(DATA_DIR / "skills.json"),
            "schedules": _json_len(DATA_DIR / "schedules.json", "tasks"),
            "uploads": upload_count,
        },
        "active_runs": len(chat_manager.get_active_runs_summary(True)),
    }


# --- Kryptering i blokke (strømmende AES-256-GCM med Scrypt) ---

def _derive_key(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P).derive(password.encode("utf-8"))


class _QueueWriter:
    """Skriver bytes ind i en begrænset kø, så eksporten strømmer direkte til browseren."""

    def __init__(self, q: queue.Queue[bytes | BaseException | None], stop: threading.Event) -> None:
        self._q = q
        self._stop = stop
        self._buf = bytearray()
        self._closed = False

    def _put(self, chunk: bytes) -> None:
        while not self._stop.is_set():
            try:
                self._q.put(chunk, timeout=0.2)
                return
            except queue.Full:
                continue
        raise BrokenPipeError("Afbrudt")

    def write(self, data: bytes | bytearray | memoryview) -> int:
        if self._closed:
            return 0
        raw = bytes(data)
        self._buf.extend(raw)
        while len(self._buf) >= _CHUNK_SIZE:
            self._put(bytes(self._buf[:_CHUNK_SIZE]))
            del self._buf[:_CHUNK_SIZE]
        return len(raw)

    def flush(self) -> None:
        if self._buf:
            self._put(bytes(self._buf))
            self._buf.clear()

    def close(self) -> None:
        if not self._closed:
            try:
                self.flush()
            except BrokenPipeError:
                pass
            self._closed = True


class _EncryptingWriter:
    """Krypterer en strøm blok for blok med AES-256-GCM uden at holde hele filen i hukommelsen."""

    def __init__(self, sink: _QueueWriter, password: str) -> None:
        self._sink = sink
        salt = os.urandom(_SALT_LEN)
        self._base_nonce = os.urandom(_BASE_NONCE_LEN)
        self._aes = AESGCM(_derive_key(password, salt))
        self._buf = bytearray()
        self._idx = 0
        self._closed = False
        self._sink.write(_MAGIC + salt + self._base_nonce)

    def _emit(self, plain: bytes, final: bool) -> None:
        nonce = self._base_nonce + struct.pack(">I", self._idx)
        aad = struct.pack(">IB", self._idx, 1 if final else 0)
        ct = self._aes.encrypt(nonce, plain, aad)
        self._sink.write(struct.pack(">IB", len(ct), 1 if final else 0))
        self._sink.write(ct)
        self._idx += 1

    def write(self, data: bytes | bytearray | memoryview) -> int:
        if self._closed:
            return 0
        raw = bytes(data)
        self._buf.extend(raw)
        while len(self._buf) >= _CHUNK_SIZE:
            self._emit(bytes(self._buf[:_CHUNK_SIZE]), final=False)
            del self._buf[:_CHUNK_SIZE]
        return len(raw)

    def close(self) -> None:
        if not self._closed:
            self._emit(bytes(self._buf), final=True)
            self._buf.clear()
            self._closed = True
            self._sink.close()


class _DecryptStream(io.RawIOBase):
    """Læser en krypteret kopi blok for blok og afviser forkert kode eller afkortet fil."""

    def __init__(self, src: io.BufferedReader, password: str) -> None:
        self._src = src
        header = self._read_exact(len(_MAGIC) + _SALT_LEN + _BASE_NONCE_LEN)
        if header is None or not header.startswith(_MAGIC):
            raise BadArchiveError("Filen ser ikke ud som en låst sikkerhedskopi.")
        salt = header[len(_MAGIC):len(_MAGIC) + _SALT_LEN]
        self._base_nonce = header[len(_MAGIC) + _SALT_LEN:]
        self._aes = AESGCM(_derive_key(password, salt))
        self._idx = 0
        self._done = False
        self._buf = bytearray()

    def readable(self) -> bool:
        return True

    def _read_exact(self, n: int) -> bytes | None:
        chunks = bytearray()
        while len(chunks) < n:
            part = self._src.read(n - len(chunks))
            if not part:
                return None if not chunks else (_ for _ in ()).throw(BadArchiveError("Filen er ikke hel."))
            chunks.extend(part)
        return bytes(chunks)

    def _next_block(self) -> None:
        head = self._read_exact(5)
        if head is None:
            raise BadArchiveError("Filen er ikke hel.")
        ct_len, flag = struct.unpack(">IB", head)
        if flag not in (0, 1) or ct_len < 16 or ct_len > _CHUNK_SIZE + 16:
            raise BadArchiveError("Filen er beskadiget og kan ikke åbnes.")
        ct = self._read_exact(ct_len)
        if ct is None:
            raise BadArchiveError("Filen er ikke hel.")
        nonce = self._base_nonce + struct.pack(">I", self._idx)
        aad = struct.pack(">IB", self._idx, flag)
        try:
            plain = self._aes.decrypt(nonce, ct, aad)
        except InvalidTag as exc:
            raise WrongPasswordError("Koden passer ikke til denne fil.") from exc
        self._idx += 1
        self._buf.extend(plain)
        if flag == 1:
            if self._src.read(1):
                raise BadArchiveError("Filen er beskadiget og kan ikke åbnes.")
            self._done = True

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        while not self._done and (size < 0 or len(self._buf) < size):
            self._next_block()
        if size < 0 or size >= len(self._buf):
            out = bytes(self._buf)
            self._buf.clear()
            return out
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def readinto(self, b: bytearray | memoryview) -> int:
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n


class _ExactReader:
    """Læser præcis det antal bytes, der blev lovet i tar-headeren, fra en allerede åben fil."""

    def __init__(self, f: io.BufferedReader, length: int) -> None:
        self._f = f
        self._left = length

    def read(self, size: int = -1) -> bytes:
        if self._left <= 0:
            return b""
        want = self._left if size < 0 or size > self._left else size
        data = self._f.read(want)
        self._left -= len(data)
        return data


# --- Eksport (strømmende tar.gz, evt. låst med kode) ---

def _add_bytes(tar: tarfile.TarFile, rel: str, raw: bytes, mode: int = 0o600, mtime: float | None = None) -> None:
    info = tarfile.TarInfo(name=rel)
    info.size = len(raw)
    info.mode = mode
    info.mtime = int(mtime if mtime is not None else time.time())
    tar.addfile(info, io.BytesIO(raw))


def _write_archive(sink: _QueueWriter, include_secrets: bool, password: str) -> dict[str, Any]:
    writer: _QueueWriter | _EncryptingWriter = _EncryptingWriter(sink, password) if password else sink
    files = _scan_files(include_secrets=include_secrets)
    now = int(time.time())
    chat_count = sum(1 for rel, _, _, _ in files if rel.startswith("chats/"))
    manifest = {
        "format": 1,
        "created_at": now,
        "created_iso": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(),
        "hub_version": APP_VERSION,
        "includes_secrets": include_secrets,
        "chat_count": chat_count,
        "project_count": _json_len(DATA_DIR / "chat_projects.json"),
        "file_count": len(files),
        "total_bytes": sum(sz for _, _, sz, _ in files),
    }
    try:
        with tarfile.open(fileobj=writer, mode="w|gz", compresslevel=6) as tar:
            _add_bytes(tar, "manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8"), 0o644, now)
            for rel, path, _, is_sec in files:
                try:
                    # Samtaler læses under CHAT_LOCK, så en samtale der skrives i imens aldrig bliver halv.
                    if rel.startswith("chats/"):
                        with chat_manager.CHAT_LOCK:
                            if not path.is_file() or path.is_symlink():
                                continue
                            raw = path.read_bytes()
                            st = path.stat()
                        try:
                            json.loads(raw)
                        except ValueError:
                            continue
                        _add_bytes(tar, rel, raw, 0o600, st.st_mtime)
                        continue
                    # Åbn én gang uden at følge symlinks, og brug fstat på den åbne fil.
                    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as fh:
                        st = os.fstat(fd)
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        mode = 0o600 if is_sec else (stat.S_IMODE(st.st_mode) or 0o644)
                        if st.st_size <= 2 * 1024 * 1024:
                            _add_bytes(tar, rel, fh.read(), mode, st.st_mtime)
                        else:
                            info = tarfile.TarInfo(name=rel)
                            info.size = st.st_size
                            info.mode = mode
                            info.mtime = int(st.st_mtime)
                            try:
                                tar.addfile(info, _ExactReader(fh, st.st_size))
                            except (OSError, ValueError) as exc:  # filen er begyndt i kopien, så resten ville blive ulæselig
                                raise RuntimeError(f"{rel} blev ændret, mens kopien blev lavet") from exc
                except (FileNotFoundError, OSError):
                    # Filen blev fjernet eller ændret imens; spring roligt over.
                    continue
    finally:
        writer.close()
    return manifest


def stream_backup(include_secrets: bool, password: str) -> Iterator[bytes]:
    q: queue.Queue[bytes | BaseException | None] = queue.Queue(maxsize=8)
    stop = threading.Event()
    result: dict[str, Any] = {}

    def producer() -> None:
        sink = _QueueWriter(q, stop)
        try:
            manifest = _write_archive(sink, include_secrets, password)
            result["manifest"] = manifest
            if not stop.is_set():
                q.put(None)
        except BrokenPipeError:
            pass
        except BaseException as exc:  # noqa: BLE001
            if not stop.is_set():
                q.put(exc)

    thread = threading.Thread(target=producer, daemon=True)
    thread.start()
    completed = False
    try:
        while True:
            item = q.get()
            if item is None:
                completed = True
                break
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        stop.set()
        while not q.empty():
            try:
                q.get_nowait()
            except queue.Empty:
                break
        thread.join(timeout=5)
    # Gem først tidspunktet for sidste kopi, når hele filen er sendt færdig.
    if completed and "manifest" in result:
        _write_meta({
            "last_backup_at": result["manifest"]["created_at"],
            "includes_secrets": include_secrets,
            "chat_count": result["manifest"]["chat_count"],
        })


# --- Staging af uploadede kopier ---

def _tidy_staging() -> None:
    if not STAGING_DIR.is_dir():
        return
    now = time.time()
    items: list[tuple[float, Path]] = []
    for f in STAGING_DIR.iterdir():
        if not f.is_file():
            continue
        try:
            age = now - f.stat().st_mtime
            if age > STAGE_TTL:
                f.unlink(missing_ok=True)
            else:
                items.append((f.stat().st_mtime, f))
        except OSError:
            continue
    items.sort(reverse=True)
    for _, old in items[MAX_STAGED:]:
        old.unlink(missing_ok=True)


def _stage_path(token: str) -> Path:
    if not _TOKEN_RE.fullmatch(token):
        raise HTTPException(status_code=400, detail="Filen er ikke længere klar. Vælg den igen.")
    path = STAGING_DIR / f"{token}.bin"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Filen er udløbet. Vælg den igen.")
    return path


def _is_encrypted_file(path: Path) -> bool:
    with open(path, "rb") as fh:
        return fh.read(len(_MAGIC)) == _MAGIC


class _LimitStream(io.RawIOBase):
    """Stopper udpakning med det samme, hvis den samlede udpakkede datamængde overstiger loftet."""

    def __init__(self, src: Any, limit: int) -> None:
        self._src = src
        self._limit = limit
        self._seen = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        data = self._src.read(size)
        if data:
            self._seen += len(data)
            if self._seen > self._limit:
                raise BadArchiveError("Kopien fylder mere end tilladt, når den pakkes ud.")
        return data

    def readinto(self, b: bytearray | memoryview) -> int:
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n


def _open_tar_reader(path: Path, password: str) -> tuple[Any, io.BufferedReader]:
    fh = open(path, "rb")
    try:
        head = fh.read(len(_MAGIC))
        fh.seek(0)
        if head == _MAGIC:
            if not password:
                fh.close()
                raise WrongPasswordError("Filen er låst med en kode.")
            inner: Any = io.BufferedReader(_DecryptStream(fh, password), buffer_size=_CHUNK_SIZE)
        else:
            if not head.startswith(b"\x1f\x8b"):
                fh.close()
                raise BadArchiveError("Filen er ikke en gyldig sikkerhedskopi.")
            inner = fh
        # Loft på samlede udpakkede tar-bytes (inkl. tar-hoveder) stopper også gzip-bomber med tomme blokke.
        gz = gzip.GzipFile(fileobj=inner, mode="rb")
        limited = io.BufferedReader(_LimitStream(gz, MAX_UNPACKED_BYTES + 64 * 1024 * 1024), buffer_size=_CHUNK_SIZE)
        return tarfile.open(fileobj=limited, mode="r|"), fh
    except BadArchiveError:
        fh.close()
        raise
    except (tarfile.TarError, gzip.BadGzipFile, OSError, EOFError) as exc:
        fh.close()
        raise BadArchiveError("Filen kunne ikke læses som en sikkerhedskopi.") from exc


def _read_member_bytes(tar: tarfile.TarFile, member: tarfile.TarInfo, total_read: list[int]) -> bytes:
    if member.size < 0 or member.size > MAX_SINGLE_FILE:
        raise BadArchiveError("En fil i kopien er for stor.")
    src = tar.extractfile(member)
    if src is None:
        return b""
    buf = bytearray()
    while True:
        chunk = src.read(_CHUNK_SIZE)
        if not chunk:
            break
        buf.extend(chunk)
        total_read[0] += len(chunk)
        if len(buf) > MAX_SINGLE_FILE or total_read[0] > MAX_UNPACKED_BYTES:
            raise BadArchiveError("Kopien fylder mere end tilladt, når den pakkes ud.")
    return bytes(buf)


def _check_member(member: tarfile.TarInfo, allow_secrets: bool) -> tuple[str, tuple[str, ...], bool, bool]:
    """Tjekker ét element i arkivet. Returnerer (rel_sti, dele, er_fil, er_kendt).

    Farlige elementer (stier ud af mappen, lænker, enheder, systemmapper eller hemmeligheder i
    en ukrypteret kopi) afviser hele arkivet. Ukendte navne skrives aldrig til /data.
    """
    if member.issym() or member.islnk() or member.ischr() or member.isblk() or member.isfifo() or member.isdev():
        raise BadArchiveError("Filen indeholder lænker eller enheder, som ikke er tilladt.")
    if not (member.isfile() or member.isdir()):
        raise BadArchiveError("Filen indeholder en type element, som ikke er tilladt.")
    rel, parts = _normalize_tar_path(member.name)
    if not parts:
        return rel, parts, False, True
    if _is_excluded(parts):
        raise BadArchiveError("Filen indeholder mapper eller filer, som ikke hører til i en kopi.")
    if _is_secret(parts) and not allow_secrets:
        raise BadArchiveError("Filen indeholder nøgler uden at være låst med en kode.")
    if member.isdir():
        return rel, parts, False, _is_allowed_restore_dir(parts, allow_secrets)
    return rel, parts, True, _is_allowed_restore_file(parts, allow_secrets)


# --- Inspektion uden ændringer ---

def inspect_archive(path: Path, password: str) -> dict[str, Any]:
    encrypted = _is_encrypted_file(path)
    if encrypted and not password:
        return {"encrypted": True, "needs_password": True}
    tar, fh = _open_tar_reader(path, password)
    total_read = [0]
    file_count = 0
    manifest: dict[str, Any] = {}
    chats_total = 0
    will_add_chats = 0
    will_update_chats = 0
    will_skip_newer_chats = 0
    will_skip_running_chats = 0
    upload_count = 0
    project_count = 0
    skill_count = 0
    schedule_count = 0
    known_files = 0
    skipped_unknown = 0
    has_secrets = False
    newest_mtime = 0

    try:
        for member in tar:
            rel, parts, is_file, is_known = _check_member(member, allow_secrets=encrypted)
            if not is_file:
                continue
            file_count += 1
            if file_count > MAX_FILES:
                raise BadArchiveError("Kopien indeholder for mange filer.")
            newest_mtime = max(newest_mtime, int(member.mtime or 0))
            raw = _read_member_bytes(tar, member, total_read)
            if not is_known:
                skipped_unknown += 1
                continue
            known_files += 1
            if rel == "manifest.json":
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                    if isinstance(parsed, dict):
                        manifest = parsed
                except (UnicodeDecodeError, ValueError):
                    pass
                continue
            if _is_secret(parts):
                has_secrets = True
                continue
            if parts[0] == "chats":
                try:
                    incoming = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise BadArchiveError("En samtale i filen er beskadiget.") from exc
                if not isinstance(incoming, dict):
                    raise BadArchiveError("En samtale i filen er beskadiget.")
                cid = parts[1][:-5]
                if incoming.get("id") and str(incoming.get("id")) != cid:
                    raise BadArchiveError("En samtale i filen har et forkert navn.")
                chats_total += 1
                if chat_manager.is_busy(cid):
                    will_skip_running_chats += 1
                else:
                    local_path = DATA_DIR / "chats" / f"{cid}.json"
                    if not local_path.exists():
                        will_add_chats += 1
                    else:
                        local_ts = _chat_ts_from_path(local_path)
                        inc_ts = _chat_ts(incoming)
                        if inc_ts > local_ts:
                            will_update_chats += 1
                        else:
                            will_skip_newer_chats += 1
            elif parts[0] == "uploads":
                upload_count += 1
            elif rel == "chat_projects.json":
                try:
                    d = json.loads(raw.decode("utf-8"))
                    if isinstance(d, list):
                        project_count = len(d)
                except (UnicodeDecodeError, ValueError):
                    pass
            elif rel == "skills.json":
                try:
                    d = json.loads(raw.decode("utf-8"))
                    if isinstance(d, list):
                        skill_count = len(d)
                except (UnicodeDecodeError, ValueError):
                    pass
            elif rel == "schedules.json":
                try:
                    d = json.loads(raw.decode("utf-8"))
                    if isinstance(d, dict) and isinstance(d.get("tasks"), list):
                        schedule_count = len(d["tasks"])
                except (UnicodeDecodeError, ValueError):
                    pass
    except BadArchiveError:
        raise
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise BadArchiveError("Filen er beskadiget og kan ikke læses.") from exc
    finally:
        try:
            tar.close()
        except Exception:
            pass
        fh.close()

    if known_files == 0:
        raise BadArchiveError("Filen indeholder ingen kendte hub-data og kan ikke bruges.")

    created_at = int(manifest.get("created_at") or newest_mtime or 0)
    hub_version = str(manifest.get("hub_version") or "")
    return {
        "encrypted": encrypted,
        "needs_password": False,
        "created_at": created_at,
        "hub_version": hub_version,
        "chat_count": chats_total,
        "project_count": project_count,
        "skill_count": skill_count,
        "schedule_count": schedule_count,
        "upload_count": upload_count,
        "has_secrets": has_secrets,
        "skipped_unknown": skipped_unknown,
        "unpacked_bytes": total_read[0],
        "plan": {
            "add_chats": will_add_chats,
            "update_chats": will_update_chats,
            "skip_newer_chats": will_skip_newer_chats,
            "skip_running_chats": will_skip_running_chats,
        },
    }


# --- Gendannelse (flet som standard, sikkerhedskopi af ændrede filer først) ---

def _chat_ts(chat: dict[str, Any]) -> float:
    return float(chat.get("updated_at") or chat.get("created_at") or 0)


def _chat_ts_from_path(path: Path) -> float:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return _chat_ts(data) if isinstance(data, dict) else 0.0
    except (OSError, ValueError):
        return 0.0


def _safe_target(rel: str) -> Path:
    base = DATA_DIR.resolve()
    target = (DATA_DIR / rel).resolve()
    if base not in target.parents:
        raise BadArchiveError("Filen peger uden for datamappen.")
    cur = DATA_DIR
    for part in Path(rel).parts:
        cur = cur / part
        if cur.is_symlink():
            raise BadArchiveError("Målplaceringen er en lænke og kan ikke overskrives.")
    return target


def _atomic_write(target: Path, data: bytes, secret: bool = False) -> None:
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Alle mapper under datamappen sikres med 0o700, og alle gendannede datafiler med 0o600.
    cur = target.parent
    data_root = DATA_DIR.resolve()
    while cur != DATA_DIR and cur.resolve() != data_root and cur != cur.parent:
        with contextlib.suppress(OSError):
            os.chmod(cur, 0o700)
        cur = cur.parent
    tmp = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    mode = 0o600
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "wb") as fh:
            fh.write(data)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def _merge_list_by_id(local: Any, incoming: Any) -> tuple[list[Any], int]:
    if not isinstance(incoming, list):
        return local if isinstance(local, list) else [], 0
    if not isinstance(local, list):
        return incoming, len(incoming)
    seen = {item.get("id") for item in local if isinstance(item, dict) and item.get("id") is not None}
    merged = list(local)
    added = 0
    for item in incoming:
        if isinstance(item, dict) and item.get("id") is not None:
            if item["id"] not in seen:
                merged.append(item)
                seen.add(item["id"])
                added += 1
    return merged, added


def _merge_json_file(rel: str, local_raw: bytes, inc_raw: bytes) -> tuple[bytes | None, int]:
    """Fletter manglende poster fra kopien ind i eksisterende JSON-fil uden at slette nyere valg."""
    try:
        local = json.loads(local_raw.decode("utf-8"))
        incoming = json.loads(inc_raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, 0

    if rel in ("chat_projects.json", "skills.json", "accounts.json", "machines.json"):
        merged, added = _merge_list_by_id(local, incoming)
        return (json.dumps(merged, indent=2, ensure_ascii=False).encode("utf-8"), added) if added else (None, 0)

    if rel == "links.json" and isinstance(local, dict) and isinstance(incoming, dict):
        mine = [x for x in local.get("links") or [] if isinstance(x, dict)]
        new = [x for x in incoming.get("links") or [] if isinstance(x, dict) and x.get("url") not in {m.get("url") for m in mine}]
        return (json.dumps({"links": mine + new}, indent=2, ensure_ascii=False).encode("utf-8"), len(new)) if new else (None, 0)

    if rel == "schedules.json" and isinstance(local, dict) and isinstance(incoming, dict):
        merged_tasks, added = _merge_list_by_id(local.get("tasks"), incoming.get("tasks"))
        if not added:
            return None, 0
        out = {**local, "tasks": merged_tasks}
        return json.dumps(out, indent=2, ensure_ascii=False).encode("utf-8"), added

    if rel == "husk.json" and isinstance(local, dict) and isinstance(incoming, dict):
        merged_tasks, added = _merge_list_by_id(local.get("tasks"), incoming.get("tasks"))
        if not added:
            return None, 0
        return json.dumps({**local, "tasks": merged_tasks}, indent=2, ensure_ascii=False).encode("utf-8"), added

    if rel == "reset_plans.json" and isinstance(local, dict) and isinstance(incoming, dict):
        out = dict(local)
        added = 0
        for acc, plan in incoming.items():
            if not isinstance(plan, dict):
                continue
            cur = out.get(acc)
            if not isinstance(cur, dict) or float(plan.get("at") or 0) > float(cur.get("at") or 0):
                out[acc] = plan
                added += 1
        return (json.dumps(out, indent=2, ensure_ascii=False).encode("utf-8"), added) if added else (None, 0)

    if rel in ("account_names.json", "claude_titles.json") and isinstance(local, dict) and isinstance(incoming, dict):
        out = dict(local)
        added = 0
        for k, v in incoming.items():
            if k not in out and v:
                out[k] = v
                added += 1
        return (json.dumps(out, indent=2, ensure_ascii=False).encode("utf-8"), added) if added else (None, 0)

    if rel == "container-looks.json" and isinstance(local, dict) and isinstance(incoming, dict):
        out = json.loads(json.dumps(local))
        added = 0
        for machine, items in incoming.items():
            if not isinstance(items, dict):
                continue
            dst = out.setdefault(machine, {})
            if isinstance(dst, dict):
                for cname, look in items.items():
                    if cname not in dst:
                        dst[cname] = look
                        added += 1
        return (json.dumps(out, indent=2, ensure_ascii=False).encode("utf-8"), added) if added else (None, 0)

    if rel == "sync_hidden.json" and isinstance(local, dict) and isinstance(incoming, dict):
        out = dict(local)
        added = 0
        for k, vals in incoming.items():
            if isinstance(vals, list):
                cur = list(out.get(k) or []) if isinstance(out.get(k), list) else []
                extra = [v for v in vals if v not in cur]
                if extra:
                    out[k] = cur + extra
                    added += len(extra)
        return (json.dumps(out, indent=2, ensure_ascii=False).encode("utf-8"), added) if added else (None, 0)

    if rel == "prefs.json" and isinstance(local, dict) and isinstance(incoming, dict):
        out = json.loads(json.dumps(local))
        added = 0
        # Kladder: nyeste tidspunkt vinder.
        loc_drafts = out.setdefault("drafts", {})
        for k, d in (incoming.get("drafts") or {}).items():
            if isinstance(d, dict):
                old = loc_drafts.get(k)
                if not isinstance(old, dict) or int(d.get("at") or 0) > int(old.get("at") or 0):
                    loc_drafts[k] = d
                    added += 1
        # Favoritter og senest set: tilføj manglende.
        for section in ("favorites", "seen"):
            dst = out.setdefault(section, {})
            for k, v in (incoming.get(section) or {}).items():
                if k not in dst:
                    dst[k] = v
                    added += 1
        for k, v in incoming.items():
            if k not in ("drafts", "favorites", "seen", "rev") and k not in out:
                out[k] = v
                added += 1
        if not added:
            return None, 0
        out["rev"] = int(out.get("rev") or 0) + 1
        return json.dumps(out, ensure_ascii=False).encode("utf-8"), added

    return None, 0


@contextlib.contextmanager
def _json_lock(rel: str, target: Path) -> Iterator[None]:
    """Modulets egen lås og derefter fillåsen. Samme rækkefølge som der, hvor filen ellers skrives."""
    with contextlib.ExitStack() as stack:
        if rel == "prefs.json":
            stack.enter_context(prefs._LOCK)
        elif rel == "accounts.json":
            stack.enter_context(accounts._lock)
        elif rel == "skills.json":
            stack.enter_context(skills_manager._sync_lock())
        stack.enter_context(filer._lock(target))
        yield


def _rotate_restore_snapshots(max_keep: int = 5) -> None:
    if not BACKUPS_DIR.is_dir():
        return
    snaps = sorted(
        (p for p in BACKUPS_DIR.iterdir() if p.is_dir() and p.name.startswith("foer-gendannelse-")),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    for old in snaps[max_keep:]:
        shutil.rmtree(old, ignore_errors=True)


def _invalidate_caches(skills_changed: bool) -> None:
    chat_manager._LIST["rev"] += 1
    with prefs._LOCK:
        prefs._cache = None
    accounts._cache = (None, [])
    guests._cache = None
    auth._ts_config = (0, {})
    if skills_changed:
        try:
            skills_manager.sync_skills_to_clis()
        except Exception:
            pass


def restore_archive(path: Path, password: str, restore_secrets: bool = False) -> dict[str, Any]:
    encrypted = _is_encrypted_file(path)
    if encrypted and not password:
        raise WrongPasswordError("Filen er låst med en kode.")
    allow_secrets = encrypted

    with _RESTORE_LOCK:
        # Først et rent gennemløb uden skrivning, så en ondsindet eller beskadiget fil afvises, før noget røres.
        tar_check, fh_check = _open_tar_reader(path, password)
        check_bytes = [0]
        check_files = 0
        check_known = 0
        try:
            for member in tar_check:
                _, _, is_file, is_known = _check_member(member, allow_secrets=allow_secrets)
                if not is_file:
                    continue
                check_files += 1
                if check_files > MAX_FILES:
                    raise BadArchiveError("Kopien indeholder for mange filer.")
                _read_member_bytes(tar_check, member, check_bytes)
                if is_known:
                    check_known += 1
        except BadArchiveError:
            raise
        except (tarfile.TarError, OSError, EOFError) as exc:
            raise BadArchiveError("Filen er beskadiget og kan ikke læses.") from exc
        finally:
            try:
                tar_check.close()
            except Exception:
                pass
            fh_check.close()

        if check_known == 0:
            raise BadArchiveError("Filen indeholder ingen kendte hub-data og kan ikke bruges.")

        # Andet gennemløb: udfør selve fletningen og gem sikkerhedskopi af enhver fil, der ændres.
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
        snap_root = BACKUPS_DIR / f"foer-gendannelse-{stamp}"
        snapped: set[str] = set()

        def snapshot(rel: str, existing: Path) -> None:
            if rel in snapped or not existing.is_file() or existing.is_symlink():
                return
            BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
            snap_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            dst = snap_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(existing, dst)
            os.chmod(dst, 0o600)
            snapped.add(rel)

        added_chats = 0
        updated_chats = 0
        skipped_newer_chats = 0
        skipped_running_chats = 0
        added_files = 0
        merged_settings = 0
        restored_secrets = 0
        skills_changed = False

        tar, fh = _open_tar_reader(path, password)
        total_read = [0]
        try:
            for member in tar:
                rel, parts, is_file, is_known = _check_member(member, allow_secrets=allow_secrets)
                if not is_file:
                    continue
                raw = _read_member_bytes(tar, member, total_read)
                if not is_known or rel == "manifest.json":
                    continue
                is_sec = _is_secret(parts)
                if is_sec and not (restore_secrets and encrypted):
                    continue

                target = _safe_target(rel)

                if parts[0] == "chats":
                    cid = parts[1][:-5]
                    try:
                        incoming = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        continue
                    if not isinstance(incoming, dict) or (incoming.get("id") and str(incoming.get("id")) != cid):
                        continue
                    # Kører der et svar, røres samtalen aldrig.
                    if chat_manager.is_busy(cid):
                        skipped_running_chats += 1
                        continue
                    with chat_manager.CHAT_LOCK:
                        if chat_manager.is_busy(cid):
                            skipped_running_chats += 1
                            continue
                        if not target.exists():
                            _atomic_write(target, raw, secret=False)
                            added_chats += 1
                        else:
                            local_ts = _chat_ts_from_path(target)
                            if _chat_ts(incoming) > local_ts:
                                snapshot(rel, target)
                                _atomic_write(target, raw, secret=False)
                                updated_chats += 1
                            else:
                                skipped_newer_chats += 1
                    continue

                if parts[0] == "uploads":
                    # Upload til en samtale, der kører lige nu, røres heller ikke.
                    if parts[1] != "fra-appen" and chat_manager.is_busy(parts[1]):
                        continue
                    if not target.exists():
                        _atomic_write(target, raw, secret=False)
                        added_files += 1
                    continue

                if is_sec:
                    # Hemmelige filer lægges kun ind, hvis de mangler, så ejerens nuværende adgang ikke ødelægges.
                    if not target.exists():
                        _atomic_write(target, raw, secret=True)
                        restored_secrets += 1
                    continue

                if not target.exists():
                    # Gemte ændringer rummer indholdet af brugerens filer, så kun hubben må læse dem.
                    if len(parts) == 1 and rel.endswith(".json"):
                        with _json_lock(rel, target):
                            if not target.exists():
                                _atomic_write(target, raw, secret=False)
                                added_files += 1
                    else:
                        _atomic_write(target, raw, secret=parts[0] == "changes")
                        added_files += 1
                    if rel == "skills.json":
                        skills_changed = True
                elif len(parts) == 1 and rel.endswith(".json"):
                    with _json_lock(rel, target):
                        merged_raw, added_n = _merge_json_file(rel, target.read_bytes(), raw)
                        if merged_raw is not None:
                            snapshot(rel, target)
                            _atomic_write(target, merged_raw, secret=False)
                            merged_settings += added_n
                            if rel == "skills.json":
                                skills_changed = True
        finally:
            try:
                tar.close()
            except Exception:
                pass
            fh.close()

        _rotate_restore_snapshots(max_keep=5)
        _invalidate_caches(skills_changed)

    return {
        "ok": True,
        "added_chats": added_chats,
        "updated_chats": updated_chats,
        "skipped_newer_chats": skipped_newer_chats,
        "skipped_running_chats": skipped_running_chats,
        "added_files": added_files,
        "merged_settings": merged_settings,
        "restored_secrets": restored_secrets,
        "snapshot_saved": bool(snapped),
        "snapshot_name": snap_root.name if snapped else "",
    }


# --- API-endepunkter ---

class DownloadBody(BaseModel):
    include_secrets: bool = False
    password: str = ""


class RestoreBody(BaseModel):
    token: str
    password: str = ""
    restore_secrets: bool = False


@router.get("/api/backup/info")
def api_backup_info(_user: str = Depends(_only_owner)):
    return backup_info()


@router.post("/api/backup/download")
def api_backup_download(body: DownloadBody, request: Request, _user: str = Depends(_only_owner)):
    password = body.password
    if body.include_secrets:
        if len(password) < _MIN_PASSWORD or not password.strip():
            raise HTTPException(
                status_code=400,
                detail=f"Vælg en kode på mindst {_MIN_PASSWORD} tegn, når nøgler og adgang skal med.",
            )
    else:
        password = ""
    security_log.record("backup_download", actor=_user, ip=auth.client_ip(request), ok=True, detail={"secrets": bool(body.include_secrets)})
    stamp = datetime.now().strftime("%Y-%m-%d")
    if body.include_secrets:
        filename = f"ai-cli-hub-kopi-med-noegler-{stamp}.tar.gz.enc"
        media_type = "application/octet-stream"
    else:
        filename = f"ai-cli-hub-kopi-{stamp}.tar.gz"
        media_type = "application/gzip"
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    }
    return StreamingResponse(stream_backup(body.include_secrets, password), media_type=media_type, headers=headers)


@router.post("/api/backup/inspect")
async def api_backup_inspect(
    file: UploadFile | None = File(default=None),
    token: str = Form(default=""),
    password: str = Form(default=""),
    _user: str = Depends(_only_owner),
):
    _tidy_staging()
    if file is not None:
        STAGING_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        new_token = secrets.token_hex(16)
        dst = STAGING_DIR / f"{new_token}.bin"
        written = 0
        try:
            with os.fdopen(os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                while True:
                    chunk = await file.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail="Filen er for stor til at blive lagt ind.")
                    out.write(chunk)
        except Exception:
            dst.unlink(missing_ok=True)
            raise
        if written == 0:
            dst.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="Filen er tom.")
        token = new_token
        path = dst
    elif token:
        path = _stage_path(token)
    else:
        raise HTTPException(status_code=400, detail="Vælg en fil først.")

    try:
        info = await asyncio.to_thread(inspect_archive, path, password)
    except WrongPasswordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BadArchiveError as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"token": token, **info}


@router.post("/api/backup/restore")
def api_backup_restore(body: RestoreBody, request: Request, _user: str = Depends(_only_owner)):
    path = _stage_path(body.token)
    who = auth.client_ip(request)

    def note(ok: bool) -> None:
        security_log.record("backup_restore", actor=_user, ip=who, ok=ok, detail={"secrets": bool(body.restore_secrets)})

    try:
        result = restore_archive(path, body.password, restore_secrets=body.restore_secrets)
    except WrongPasswordError as exc:
        note(False)
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BadArchiveError as exc:
        note(False)
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from None
    note(True)
    path.unlink(missing_ok=True)
    return result


# --- Automatisk snapshot-rotation & driftshelbred ---

def scheduled_snapshot(
    password: str = "",
    include_secrets: bool = False,
    keep_days: int = 7,
) -> dict[str, Any]:
    """Laver et lokalt snapshot i BACKUPS_DIR og sletter automatiske snapshots ældre end `keep_days` døgn."""
    pwd = password or secret_env.get("AI_HUB_BACKUP_PASSWORD")
    encrypted = len(pwd) >= _MIN_PASSWORD and bool(pwd.strip())
    use_secrets = bool(include_secrets and encrypted)
    use_password = pwd if encrypted else ""

    BACKUPS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(BACKUPS_DIR, 0o700)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    ext = "tar.gz.enc" if encrypted else "tar.gz"
    dest = BACKUPS_DIR / f"auto-{stamp}.{ext}"
    tmp = BACKUPS_DIR / f".auto-{stamp}.{secrets.token_hex(4)}.tmp"
    written = 0
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            for chunk in stream_backup(use_secrets, use_password):
                out.write(chunk)
                written += len(chunk)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)

    now = time.time()
    meta = _read_meta()
    meta["last_backup_at"] = int(meta.get("last_backup_at") or now)
    meta["last_snapshot_at"] = int(now)
    meta["last_snapshot_file"] = dest.name
    _write_meta(meta)

    cutoff = now - max(1, int(keep_days)) * 86400
    removed = 0
    snaps = sorted(
        (p for p in BACKUPS_DIR.iterdir() if p.is_file() and p.name.startswith("auto-")),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    for old in snaps[1:]:
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue

    return {
        "ok": True,
        "file": dest.name,
        "path": str(dest),
        "bytes": written,
        "encrypted": encrypted,
        "includes_secrets": use_secrets,
        "created_at": int(now),
        "removed": removed,
    }


def status() -> dict[str, Any]:
    """Kort status om seneste sikkerhedskopi til driftshelbred."""
    meta = _read_meta()
    last_at = int(meta.get("last_backup_at") or 0)
    now = time.time()
    age_s = max(0, int(now - last_at)) if last_at else None
    age_days = round(age_s / 86400, 1) if age_s is not None else None
    auto_count = 0
    restore_count = 0
    if BACKUPS_DIR.is_dir():
        for p in BACKUPS_DIR.iterdir():
            if p.is_file() and p.name.startswith("auto-"):
                auto_count += 1
            elif p.is_dir() and p.name.startswith("foer-gendannelse-"):
                restore_count += 1
    return {
        "last_backup_at": last_at,
        "last_snapshot_at": int(meta.get("last_snapshot_at") or 0),
        "age_s": age_s,
        "age_days": age_days,
        "stale": last_at == 0 or (age_days is not None and age_days > 14),
        "includes_secrets": bool(meta.get("includes_secrets")),
        "auto_snapshots": auto_count,
        "restore_snapshots": restore_count,
    }
