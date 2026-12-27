"""Samlet driftshelbred for AI CLI Hub.

Samler version, container/supervisor-status, stemme/GPU, Remote Control, hukommelsesvagt,
reserve, backup, diskforbrug, sikkerhedslog og konkrete advarsler i ét hurtigt opslag.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app import backup, guests, handover, ram_guard, rc_manager, reserve, self_update, voice_worker
from app.auth import get_current_user

router = APIRouter()

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
IMAGE_DIR = Path(os.environ.get("AI_HUB_IMAGE_DIR", "/opt/ai-cli-hub"))
ROOT_DIR = Path(__file__).resolve().parent.parent
DISK_FOLDERS = ("chats", "releases", "proeverum", "whisper-models", "logs", "backups")
BACKUP_WARN_DAYS = 14


def _only_owner(request: Request, user: str = Depends(get_current_user)) -> str:
    if guests.current(request) or user == "guest":
        raise HTTPException(status_code=403, detail="Kun hubbens ejer må se fuldt driftshelbred.")
    return user


def _dir_size(path: Path) -> int:
    if not path.is_dir() or path.is_symlink():
        return 0
    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _disk_summary() -> dict[str, Any]:
    folders: dict[str, dict[str, Any]] = {}
    for name in DISK_FOLDERS:
        size = _dir_size(DATA_DIR / name)
        folders[name] = {"bytes": size, "mb": round(size / (1024 * 1024), 1)}
    usage: dict[str, Any] = {}
    try:
        du = shutil.disk_usage(DATA_DIR if DATA_DIR.exists() else Path("/"))
        usage = {
            "total_bytes": du.total,
            "used_bytes": du.used,
            "free_bytes": du.free,
            "free_gb": round(du.free / (1024**3), 1),
        }
    except OSError:
        pass
    return {"folders": folders, "usage": usage}


def _find_file(name: str) -> Path | None:
    # Kildemappen først: kører billedets egen udgave, er ROOT_DIR billedet selv og kan aldrig se forældet ud.
    for base in (self_update.CONTAINER_SRC_DIR, ROOT_DIR, IMAGE_DIR):
        cand = base / name
        if cand.is_file():
            return cand
    return None


def _supervisor_status() -> tuple[str, dict[str, Any]]:
    sup_info = handover.ask("status", timeout=1.0) or {}
    active_slot = str(sup_info.get("slot") or ("supervised" if sup_info else "direct"))

    running_hash = os.environ.get("AI_HUB_SUPERVISOR_HASH", "").strip()
    running_base = os.environ.get("AI_HUB_BASE_VERSION", "").strip()
    if not running_base and sup_info.get("base") is not None:
        running_base = str(sup_info["base"])

    sup_path = _find_file("supervisor.py")
    current_hash = ""
    if sup_path:
        with contextlib.suppress(OSError):
            current_hash = hashlib.sha256(sup_path.read_bytes()).hexdigest()[:12]

    base_path = _find_file("BASE")
    current_base = ""
    if base_path:
        with contextlib.suppress(OSError):
            current_base = base_path.read_text(encoding="utf-8").strip()

    hash_mismatch = bool(running_hash and current_hash and running_hash != current_hash)
    base_mismatch = bool(running_base and current_base and running_base != current_base)
    needs_rebuild = hash_mismatch or base_mismatch
    match = not needs_rebuild

    return active_slot, {
        "running_hash": running_hash,
        "current_hash": current_hash,
        "running_base": running_base,
        "current_base": current_base,
        "match": match,
        "needs_container_rebuild": needs_rebuild,
    }


def _security_recent(limit: int = 20) -> list[dict[str, Any]]:
    try:
        from app import security_log
        rows = security_log.recent(limit)
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


def collect_health() -> dict[str, Any]:
    """Samler samlet driftshelbred og konkrete advarsler på dansk."""
    warnings: list[str] = []

    active_slot, sup = _supervisor_status()
    if sup["needs_container_rebuild"]:
        warnings.append("Containerens base-image eller supervisor.py er forældet og bør genbygges.")

    try:
        voice = voice_worker.status()
    except Exception as exc:
        voice = {"device": "error", "error": str(exc)}
    if voice.get("device") == "cpu":
        warnings.append("Talegenkendelse (Whisper) kører på CPU i stedet for GPU (CUDA).")

    try:
        rc = rc_manager.health_summary()
    except Exception as exc:
        rc = {"total": 0, "running": 0, "waiting": [], "errors": [], "fails": {}, "error": str(exc)}
    if rc.get("errors") or rc.get("fails"):
        n_err = max(len(rc.get("errors") or []), len(rc.get("fails") or {}))
        warnings.append(f"Remote Control har fejl på {n_err} tjeneste(r).")
    if rc.get("waiting"):
        warnings.append(f"Remote Control venter på brugersvar ({', '.join(rc['waiting'])}).")
    if rc.get("lost"):
        warnings.append(f"Remote Control har mistet forbindelsen ({', '.join(rc['lost'])}).")

    try:
        ram = ram_guard.status()
    except Exception as exc:
        ram = {"level": 0, "error": str(exc)}
    try:
        ram_level = max(int(ram.get("level") or 0), int(ram_guard.level() or 0))
    except Exception:
        ram_level = int(ram.get("level") or 0)
    ram["level"] = ram_level
    if ram_level >= 2:
        warnings.append(f"Højt hukommelsespres på serveren (RAM-trin {ram_level}).")

    try:
        res_info = reserve.telemetry()
    except Exception as exc:
        res_info = {"configured": False, "error": str(exc)}
    if res_info.get("configured"):
        if not res_info.get("reachable"):
            warnings.append("Reserve-serveren svarer ikke.")
        elif res_info.get("sync_age_s") is not None and res_info["sync_age_s"] > 3600:
            warnings.append("Reserven har ikke synkroniseret i over en time.")
        if res_info.get("clock_skew_s") is not None and abs(res_info["clock_skew_s"]) > 30:
            warnings.append(f"Tidsafvigelse mod reserve-serveren ({res_info['clock_skew_s']} s).")

    try:
        bak = backup.status()
    except Exception as exc:
        bak = {"last_backup_at": 0, "age_days": None, "stale": True, "error": str(exc)}
    age_days = bak.get("age_days")
    if not bak.get("last_backup_at"):
        warnings.append("Der er endnu ikke taget en sikkerhedskopi.")
    elif age_days is not None and age_days > BACKUP_WARN_DAYS:
        warnings.append(f"Seneste sikkerhedskopi er {int(age_days)} dage gammel (over {BACKUP_WARN_DAYS} dage).")

    disk = _disk_summary()
    free_bytes = (disk.get("usage") or {}).get("free_bytes")
    if isinstance(free_bytes, int) and free_bytes < 5 * 1024**3:
        warnings.append(f"Lav ledig diskplads på datadrev ({disk['usage'].get('free_gb')} GB fri).")

    security = _security_recent(20)

    return {
        "ok": len(warnings) == 0,
        "collected_at": int(time.time()),
        "app_version": self_update.APP_VERSION,
        "active_slot": active_slot,
        "supervisor_match": sup["match"],
        "needs_container_rebuild": sup["needs_container_rebuild"],
        "supervisor": sup,
        "voice": voice,
        "rc": rc,
        "ram": ram,
        "reserve": res_info,
        "backup": bak,
        "disk": disk,
        "security": security,
        "warnings": warnings,
    }


@router.get("/api/health/full")
async def api_health_full(_user: str = Depends(_only_owner)) -> dict[str, Any]:
    return await asyncio.to_thread(collect_health)  # mapper, tmux og nvidia-smi må ikke stoppe de andre svar
