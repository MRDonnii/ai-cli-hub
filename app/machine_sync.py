"""Henter lokale CLI-samtaler (Claude Code, Codex og Gemini/Antigravity) fra brugerens øvrige SSH-maskiner.

Filerne spejles læse-sikkert ind under DATA_DIR/remote_cli/<maskin-id>/, så hubbens historik og søgning
viser dem side om side med hubbens egne samtaler uden nogensinde at røre noget på den anden maskine."""
from __future__ import annotations

import io
import json
import os
import posixpath
import secrets
import subprocess
import tarfile
import threading
import time
import zlib
from pathlib import Path
from typing import Any

from app import chat_import, machines_manager

_LOCK = threading.Lock()
_LAST_BG_SYNC = 0.0
_BG_INTERVAL_SEC = 600  # hvert 10. minut i baggrunden
_MAX_ARCHIVE_BYTES = 80 * 1024 * 1024
_MAX_SINGLE_FILE_BYTES = 16 * 1024 * 1024
_SINCE_MARGIN_SEC = 120  # overlap, så en fil, der blev skrevet under sidste runde, ikke smutter


def _remote_root() -> Path:
    base = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
    return base / "remote_cli"


def _own_home_marker() -> str:
    home = Path(os.environ.get("HOME", "/root"))
    marker = home / ".aihub-home-id"
    try:
        if marker.is_file():
            val = marker.read_text(encoding="utf-8").strip()
            if val:
                return val
        val = secrets.token_hex(12)
        home.mkdir(parents=True, exist_ok=True)
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(val + "\n")
        return val
    except OSError:
        return ""


def _safe_rel_path(member_name: str) -> str | None:
    clean = posixpath.normpath(member_name.lstrip("/"))
    if not clean or clean == "." or clean.startswith("..") or "/../" in f"/{clean}/":
        return None
    top = clean.split("/", 1)[0]
    if not (top.startswith(".claude") or top.startswith(".codex") or top == ".gemini"):
        return None
    if not (clean.endswith(".jsonl") or clean.endswith("conversation_summaries.db")):
        return None
    return clean


def _remote_collect_script(own_marker: str, days: int = 30, since_age: int = 0) -> str:
    # since_age: sekunder siden sidste vellykkede synk. Regnet som alder, så maskinens ur ikke behøver passe med hubbens.
    window = min(since_age, int(days) * 86400) if since_age > 0 else int(days) * 86400
    # Bruger python3 på den fjerne maskine (eller find+tar fallback), så stier og størrelser filtreres sikkert
    return (
        "cd \"$HOME\" 2>/dev/null || exit 0; "
        f"[ -f .aihub-home-id ] && [ \"$(cat .aihub-home-id 2>/dev/null)\" = \"{own_marker}\" ] && exit 0; "
        "python3 -c '"
        "import io, os, pathlib, sys, tarfile, tempfile, time\n"
        f"cutoff = time.time() - {int(window)}\n"
        "files = []\n"
        "for root_name in sorted(os.listdir(\".\")):\n"
        "    if not (root_name.startswith(\".claude\") or root_name.startswith(\".codex\") or root_name == \".gemini\"):\n"
        "        continue\n"
        "    if not os.path.isdir(root_name):\n"
        "        continue\n"
        "    for dp, dns, fns in os.walk(root_name):\n"
        "        dns[:] = [d for d in dns if d not in (\"cache\", \"daemon\", \"crashes\", \"telemetry\", \"media_cas\", \".tmp\", \"backups\")]\n"
        "        for fn in fns:\n"
        "            if not (fn.endswith(\".jsonl\") or fn == \"conversation_summaries.db\"):\n"
        "                continue\n"
        "            rel = os.path.join(dp, fn)\n"
        "            if root_name.startswith(\".claude\") and \"/projects/\" not in \"/\" + rel:\n"
        "                continue\n"
        "            if root_name.startswith(\".codex\") and not (\"/sessions/\" in \"/\" + rel or fn == \"session_index.jsonl\"):\n"
        "                continue\n"
        "            if root_name == \".gemini\" and not (rel.endswith(\"/transcript.jsonl\") or fn == \"conversation_summaries.db\"):\n"
        "                continue\n"
        "            try:\n"
        "                st = os.lstat(rel)\n"
        "            except OSError:\n"
        "                continue\n"
        f"            if not os.path.isfile(rel) or os.path.islink(rel) or st.st_size <= 0 or st.st_size > {_MAX_SINGLE_FILE_BYTES}:\n"
        "                continue\n"
        "            if st.st_mtime < cutoff and fn != \"conversation_summaries.db\":\n"
        "                continue\n"
        "            files.append((st.st_mtime, rel))\n"
        "files.sort(reverse=True)\n"
        "total = 0\n"
        "with tarfile.open(fileobj=sys.stdout.buffer, mode=\"w|gz\") as tf:\n"
        "    for mtime, rel in files[:250]:\n"
        "        snap = tmp = \"\"\n"
        # Er databasen i brug, ligger de nyeste rækker i -wal, så der sendes et samlet øjebliksbillede
        "        if rel.endswith(\".db\") and os.path.exists(rel + \"-wal\"):\n"
        "            try:\n"
        "                import sqlite3\n"
        "                mtime = max(mtime, os.path.getmtime(rel + \"-wal\"))\n"
        "                fd, tmp = tempfile.mkstemp()\n"
        "                os.close(fd)\n"
        "                src = sqlite3.connect(pathlib.Path(rel).resolve().as_uri() + \"?mode=ro\", uri=True)\n"
        "                dst = sqlite3.connect(tmp)\n"
        "                src.backup(dst)\n"
        "                dst.execute(\"PRAGMA journal_mode=DELETE\")\n"
        "                dst.close()\n"
        "                src.close()\n"
        "                snap = tmp\n"
        "            except Exception:\n"
        "                if tmp:\n"
        "                    os.remove(tmp)\n"
        "        try:\n"
        "            sz = os.path.getsize(snap or rel)\n"
        "        except OSError:\n"
        "            continue\n"
        f"        if total + sz > {_MAX_ARCHIVE_BYTES}:\n"
        "            break\n"
        "        total += sz\n"
        # Kan filen ikke åbnes, springes den over, så resten stadig kommer med
        "        try:\n"
        "            fh = open(snap or rel, \"rb\")\n"
        "        except OSError:\n"
        "            continue\n"
        "        with fh:\n"
        "            info = tf.gettarinfo(arcname=rel, fileobj=fh)\n"
        "            if snap:\n"
        "                info.mtime = mtime\n"
        "            tf.addfile(info, fh)\n"
        "        if snap:\n"
        "            os.remove(snap)\n"
        "'"
    )


def eligible_machines() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in machines_manager._load():
        if machines_manager.is_local(m) or machines_manager.is_unraid(m) or machines_manager.is_fleetdeck(m):
            continue
        if m.get("os") == "windows":
            continue
        if not m.get("ssh"):
            continue
        out.append({"id": m["id"], "name": m.get("name") or m["id"], "ssh": m["ssh"]})
    return out


def sync_machine(machine: dict[str, Any], days: int = 30) -> dict[str, Any]:
    mid = str(machine["id"])
    mname = str(machine.get("name") or mid)
    marker = _own_home_marker()
    dest_root = _remote_root() / mid
    meta_path = dest_root / "_machine.json"
    try:
        last = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    # Tiden gælder kun samme adresse; er spejlet væk eller maskinen en anden, hentes alt igen
    ok_at = int(last.get("ok_at") or 0) if last.get("ssh") == machine.get("ssh") else 0
    started = int(time.time())
    since_age = started - ok_at + _SINCE_MARGIN_SEC if ok_at and ok_at <= started else 0
    cmd = machines_manager.argv(machine, _remote_collect_script(marker, days=days, since_age=since_age), raw=True, mux=True)
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=35)
    except subprocess.TimeoutExpired:
        return {"id": mid, "name": mname, "ok": False, "files": 0, "error": "Svarede ikke inden for tidsgrænsen"}
    except OSError as exc:
        return {"id": mid, "name": mname, "ok": False, "files": 0, "error": str(exc)}

    if proc.returncode != 0:  # et halvt arkiv bruges ikke
        err = (proc.stderr.decode("utf-8", errors="replace").strip().splitlines() or ["Kunne ikke nå maskinen"])[-1][:140]
        return {"id": mid, "name": mname, "ok": False, "files": 0, "error": err}

    if not proc.stdout:
        return {"id": mid, "name": mname, "ok": True, "files": 0}

    if len(proc.stdout) > _MAX_ARCHIVE_BYTES + 1024 * 1024:
        return {"id": mid, "name": mname, "ok": False, "files": 0, "error": "Arkivet var for stort"}

    dest_root.mkdir(parents=True, exist_ok=True)
    meta = {"id": mid, "name": mname, "synced_at": int(time.time()), "ssh": machine.get("ssh"), "ok_at": ok_at}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    extracted = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile() or member.size <= 0 or member.size > _MAX_SINGLE_FILE_BYTES:
                    continue
                rel = _safe_rel_path(member.name)
                if not rel:
                    continue
                target = (dest_root / rel).resolve()
                if not str(target).startswith(str(dest_root.resolve()) + os.sep):
                    continue
                fobj = tf.extractfile(member)
                if not fobj:
                    continue
                data = fobj.read(_MAX_SINGLE_FILE_BYTES + 1)
                if len(data) > _MAX_SINGLE_FILE_BYTES:
                    continue
                is_db = target.suffix == ".db"
                if target.is_file():
                    try:
                        st = target.stat()
                        if st.st_size == len(data) and (target.read_bytes() == data if is_db else abs(st.st_mtime - member.mtime) < 1.0):
                            continue
                    except OSError:
                        pass
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
                tmp.write_bytes(data)
                os.utime(tmp, (member.mtime, member.mtime))
                tmp.replace(target)
                if is_db:  # rester fra en ældre kopi må ikke læses oven i den nye
                    for extra in ("-wal", "-shm"):
                        target.with_name(target.name + extra).unlink(missing_ok=True)
                extracted += 1
        meta_path.write_text(json.dumps({**meta, "ok_at": started}, ensure_ascii=False), encoding="utf-8")
    except (tarfile.TarError, OSError, EOFError, zlib.error):
        return {"id": mid, "name": mname, "ok": False, "files": extracted, "error": "Kunne ikke læse filerne fra maskinen"}

    return {"id": mid, "name": mname, "ok": True, "files": extracted}


def _sync_safely(machine: dict[str, Any]) -> dict[str, Any]:
    """Én maskine, der fejler uventet, må ikke stoppe de andre."""
    try:
        return sync_machine(machine)
    except Exception as exc:
        print(f"Maskinsynk fejlede for {machine.get('id')}: {exc!r}", flush=True)
        return {"id": machine.get("id"), "name": machine.get("name") or machine.get("id"), "ok": False, "files": 0, "error": "Kunne ikke læse filerne fra maskinen"}


def sync_all_machines(force: bool = False) -> dict[str, Any]:
    global _LAST_BG_SYNC
    now = time.monotonic()
    if not force and (now - _LAST_BG_SYNC) < _BG_INTERVAL_SEC:
        return {"skipped": True, "machines": []}
    if not _LOCK.acquire(blocking=force):
        return {"skipped": True, "machines": []}
    try:
        _LAST_BG_SYNC = time.monotonic()
        full_list = [
            m for m in machines_manager._load()
            if not machines_manager.is_local(m) and not machines_manager.is_unraid(m) and not machines_manager.is_fleetdeck(m) and m.get("os") != "windows" and m.get("ssh")
        ]
        results = [_sync_safely(m) for m in full_list]
        total_files = sum(int(r.get("files") or 0) for r in results)
        summary = {
            "last_machine_sync": int(time.time()),
            "machine_results": results,
            "machine_files_updated": total_files,
        }
        chat_import._record_status(summary)
        return {"skipped": False, "machines": results, "files_updated": total_files}
    finally:
        _LOCK.release()


def list_synced_dirs() -> list[dict[str, Any]]:
    """Returnerer spejlede maskinmapper under DATA_DIR/remote_cli/<mid>/ til history_manager."""
    root = _remote_root()
    if not root.is_dir():
        return []
    known_names = {m["id"]: m.get("name") or m["id"] for m in machines_manager._load()}
    out: list[dict[str, Any]] = []
    for sub in sorted(root.iterdir()):
        if not sub.is_dir() or sub.name.startswith("."):
            continue
        mname = known_names.get(sub.name, sub.name)
        meta_file = sub / "_machine.json"
        if meta_file.is_file():
            try:
                mname = str(json.loads(meta_file.read_text(encoding="utf-8")).get("name") or mname)
            except (OSError, ValueError):
                pass
        out.append({"id": sub.name, "name": mname, "path": sub})
    return out
