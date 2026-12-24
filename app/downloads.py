"""Desktop-appen til Windows og Mac: finder nyeste udgave, henter den til hubben og viser, hvor langt den er."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import threading
import time
import urllib.request
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.self_update import APP_VERSION, GITHUB_REPO

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
CACHE_DIR = DATA_DIR / "downloads"
LOCAL_DIR = Path(os.environ.get("AI_HUB_RELEASES_DIR", "/data/releases"))
PLATFORMS = {"windows": "Windows (64-bit)", "mac-arm64": "Mac med Apple-chip", "mac-x64": "Mac med Intel-chip"}
BUILD_SECONDS = 16 * 60  # Et byg på GitHub tager normalt omkring et kvarter.

_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
_api_cache: dict[str, tuple[float, Any]] = {}


def _matches(name: str, platform: str) -> bool:
    n = name.lower()
    if platform == "windows":
        return n.endswith((".exe", ".msi")) and "win" in n and "arm64" not in n
    if not n.endswith(".dmg") or "mac" not in n:
        return False
    return ("arm64" in n) == (platform == "mac-arm64")


def _version(name: str) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?", name)
    return tuple(int(x) if x else 999 for x in m.groups()) if m else (0,)


def _label(name: str) -> str:
    m = re.search(r"\d+\.\d+\.\d+(?:-beta\.\d+)?", name)
    return m.group(0) if m else ""


def _api(path: str, ttl: int) -> Any:
    hit = _api_cache.get(path)
    if hit and time.time() < hit[0]:
        return hit[1]
    req = urllib.request.Request(f"https://api.github.com/repos/{GITHUB_REPO}/{path}",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": f"AI-CLI-Hub/{APP_VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=8) as res:
            data = json.load(res)
    except (OSError, ValueError, http.client.HTTPException):
        data, ttl = hit[1] if hit else None, 30  # prøves snart igen
    _api_cache[path] = (time.time() + ttl, data)
    return data


def _on_disk(platform: str) -> Path | None:
    files = [p for d in (LOCAL_DIR, CACHE_DIR) if d.is_dir() for p in d.iterdir() if p.is_file() and _matches(p.name, platform)]
    return max(files, key=lambda p: _version(p.name), default=None)


def _on_github(platform: str) -> dict[str, Any] | None:
    assets = [a for r in _api("releases?per_page=20", 300) or [] if not r.get("draft")
              for a in r.get("assets", []) if _matches(a["name"], platform)]
    return max(assets, key=lambda a: _version(a["name"]), default=None)


def _renews(version: str) -> bool:
    """Kan appen i denne udgave opdatere sig selv? Så ligger latest.json på udgivelsen sammen med apperne.

    Under bygget ligger den forriges latest.json der, så appen altid kan søge. Derfor skal alle filerne også være på plads.
    """
    def ready(names: list[str]) -> bool:
        return "latest.json" in names and all(any(n.endswith(end) for n in names) for end in ("arm64-mac.app.tar.gz", "intel-mac.app.tar.gz", "win-setup.exe"))

    return bool(version) and any(r.get("tag_name", "").removeprefix("v") == version and ready([a["name"] for a in r.get("assets", [])])
                                 for r in _api("releases?per_page=20", 300) or [] if not r.get("draft"))


def _build() -> dict[str, Any] | None:
    """Et byg, der er i gang på GitHub lige nu."""
    runs = (_api("actions/runs?per_page=5", 120) or {}).get("workflow_runs", [])
    run = next((r for r in runs if r.get("status") in ("queued", "in_progress", "waiting", "pending")), None)
    if not run:
        return None
    started = datetime.fromisoformat(run["run_started_at"].replace("Z", "+00:00"))
    seconds = (datetime.now(timezone.utc) - started).total_seconds()
    return {"version": _label(run.get("head_branch") or ""), "percent": min(95, int(100 * seconds / BUILD_SECONDS)),
            "minutes_left": max(1, round((BUILD_SECONDS - seconds) / 60))}


def _fetch(platform: str, asset: dict[str, Any], job: dict[str, Any]) -> None:
    target = CACHE_DIR / Path(asset["name"]).name
    tmp = target.with_name(target.name + ".part")
    seen = hashlib.sha256()
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": f"AI-CLI-Hub/{APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=30) as res, tmp.open("wb") as fh:
            while chunk := res.read(65536):
                fh.write(chunk)
                seen.update(chunk)
                job["bytes"] += len(chunk)
        if tmp.stat().st_size != asset["size"]:
            raise OSError("Filen blev ikke hentet helt")
        want = str(asset.get("digest") or "")  # GitHub oplyser det for nyere filer
        if want.startswith("sha256:") and want != f"sha256:{seen.hexdigest()}":
            raise OSError("Filen er ikke den, der ligger på GitHub")
        tmp.replace(target)
        for old in CACHE_DIR.iterdir():
            if old != target and _matches(old.name, platform):
                old.unlink(missing_ok=True)
    except (OSError, http.client.HTTPException) as exc:
        job["error"] = str(exc) or "Forbindelsen blev afbrudt"
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
    finally:
        job["done"] = True


def status(platform: str) -> dict[str, Any]:
    if platform not in PLATFORMS:
        raise ValueError("Ukendt system")
    base = {"platform": platform, "name": PLATFORMS[platform], "hub_version": APP_VERSION}
    disk, asset = _on_disk(platform), _on_github(platform)
    build = _build()
    if asset and (not disk or _version(asset["name"]) > _version(disk.name)):
        with _lock:
            job = _jobs.get(platform)
            if not job or job["file"] != asset["name"] or (job["done"] and time.time() - job["at"] > 30):
                job = _jobs[platform] = {"file": asset["name"], "bytes": 0, "size": asset["size"], "done": False, "error": "", "at": time.time()}
                threading.Thread(target=_fetch, args=(platform, asset, job), daemon=True).start()
        if not job["done"]:
            return {**base, "state": "fetching", "version": _label(asset["name"]), "percent": int(100 * job["bytes"] / max(1, job["size"]))}
        disk = _on_disk(platform)
        if job["error"] and not disk:
            return {**base, "state": "error", "message": job["error"]}
    if disk:
        version = _label(disk.name)
        return {**base, "state": "ready", "version": version, "renews": _renews(version), "file": disk.name, "size": disk.stat().st_size, "build": build}
    if build:
        return {**base, "state": "building", **build}
    return {**base, "state": "missing"}


def file_for(platform: str) -> Path | None:
    return _on_disk(platform) if platform in PLATFORMS else None
