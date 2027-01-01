from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

from app import account_names, accounts
from app.self_update import _parse_version

HOME = Path(os.environ.get("HOME", "/home/aihub"))
LOCAL_BIN = HOME / ".local" / "bin"

_VERSION_CACHE: dict[str, tuple[float, str | None]] = {}
_CACHE_TTL = 600  # 10 minutter
UPDATE_TIMEOUT_S = 300  # maks. tid for en CLI-opdatering, så slot-skift aldrig blokeres permanent

_UPDATE_JOBS: dict[str, dict[str, Any]] = {}
_UPDATE_TASKS: dict[str, asyncio.Task[None]] = {}


def _find_bin(name: str) -> str | None:
    candidate = LOCAL_BIN / name
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return shutil.which(name)


def _run_quick(cmd: list[str], env: dict[str, str] | None = None, timeout: int = 8) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env or os.environ.copy(),
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return proc.returncode, out
    except Exception as exc:
        return 1, str(exc)


async def _fetch_npm_dist_tag(package: str, tag: str = "latest") -> str | None:
    cache_key = f"npm:{package}:{tag}"
    now = time.time()
    if cache_key in _VERSION_CACHE:
        ts, val = _VERSION_CACHE[cache_key]
        if now - ts < _CACHE_TTL:
            return val
    url = f"https://registry.npmjs.org/-/package/{package}/dist-tags"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                val = resp.json().get(tag)
                _VERSION_CACHE[cache_key] = (now, val)
                return val
    except Exception:
        pass
    return None


def _claude_channel() -> str:
    settings_path = HOME / ".claude" / "settings.json"
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
        if data.get("autoUpdatesChannel") == "stable":
            return "stable"
    except Exception:
        pass
    return "latest"


def _version(out: str) -> str | None:
    """Kun selve versionsnummeret. Nogle programmer svarer med en status i stedet, og den skal ikke vises."""
    m = re.search(r"(?<![\w.])v?(\d+\.\d+[\w.+-]*)", out)
    return m[1].rstrip(".") if m else None


def _newer(latest: str | None, installed: str | None) -> bool:
    """Programmerne opdaterer også sig selv og kan være foran det nummer, hubben kender."""
    return bool(latest and installed) and _parse_version(latest) > _parse_version(installed)


async def _fetch_grok_latest(grok_bin: str | None) -> str | None:
    if not grok_bin:
        return None
    cached = _VERSION_CACHE.get("grok")
    now = time.time()
    if cached and now - cached[0] < _VERSION_TTL:
        return cached[1]
    rc, out = await asyncio.to_thread(_run_quick, [grok_bin, "update", "--check", "--json"], None, 6)
    latest = None
    if rc == 0 and out:
        try:
            data = json.loads(out)
            latest = _version(str(data.get("latestVersion") or ""))
        except (ValueError, AttributeError):
            pass
    _VERSION_CACHE["grok"] = (now, latest)
    return latest


async def get_cli_status(force_refresh: bool = False) -> list[dict[str, Any]]:
    if force_refresh:
        _VERSION_CACHE.clear()

    claude_bin = _find_bin("claude")
    codex_bin = _find_bin("codex")
    agy_bin = _find_bin("agy")
    grok_bin = _find_bin("grok")
    gh_bin = _find_bin("gh")

    async def version(path: str | None) -> str | None:
        rc, out = await asyncio.to_thread(_run_quick, [path, "--version"]) if path else (1, "")
        return _version(out) if rc == 0 else None

    claude_ver, codex_ver, agy_ver, grok_ver, gh_ver = [await version(b) for b in (claude_bin, codex_bin, agy_bin, grok_bin, gh_bin)]

    claude_latest, codex_latest, grok_latest = await asyncio.gather(
        _fetch_npm_dist_tag("@anthropic-ai/claude-code", _claude_channel()),
        _fetch_npm_dist_tag("@openai/codex", "latest"),
        _fetch_grok_latest(grok_bin),
    )

    return [
        {
            "id": "claude",
            "name": "Claude Code",
            "vendor": "Anthropic",
            "installed": bool(claude_bin),
            "paused": accounts.family_paused("claude"),
            "path": claude_bin,
            "version": claude_ver,
            "latest": claude_latest,
            "update_available": False if accounts.family_paused("claude") else _newer(claude_latest, claude_ver),
            "can_update": bool(claude_bin),
            "job": _UPDATE_JOBS.get("claude"),
        },
        {
            "id": "codex",
            "name": "Codex CLI (GPT)",
            "vendor": "OpenAI",
            "installed": bool(codex_bin),
            "paused": accounts.family_paused("codex"),
            "path": codex_bin,
            "version": codex_ver,
            "latest": codex_latest,
            "update_available": False if accounts.family_paused("codex") else _newer(codex_latest, codex_ver),
            "can_update": bool(codex_bin),
            "job": _UPDATE_JOBS.get("codex"),
        },
        {
            "id": "agy",
            "name": "Antigravity CLI (agy)",
            "vendor": "Google",
            "installed": bool(agy_bin),
            "paused": accounts.family_paused("agy"),
            "path": agy_bin,
            "version": agy_ver,
            "latest": None,
            "update_available": False,
            "can_update": bool(agy_bin),
            "job": _UPDATE_JOBS.get("agy"),
        },
        {
            "id": "grok",
            "name": "Grok Build (xAI)",
            "vendor": "xAI",
            "installed": bool(grok_bin),
            "paused": accounts.family_paused("grok"),
            "path": grok_bin,
            "version": grok_ver,
            "latest": grok_latest,
            "update_available": False if accounts.family_paused("grok") else _newer(grok_latest, grok_ver),
            "can_update": bool(grok_bin),
            "job": _UPDATE_JOBS.get("grok"),
        },
        {
            "id": "gh",
            "name": "GitHub CLI (gh)",
            "vendor": "GitHub",
            "installed": bool(gh_bin),
            "paused": False,
            "path": gh_bin,
            "version": gh_ver,
            "latest": None,
            "update_available": False,
            "can_update": False,
            "job": _UPDATE_JOBS.get("gh"),
        },
    ]


async def start_cli_update(cli_id: str) -> dict[str, Any]:
    if cli_id not in ("claude", "codex", "agy", "grok"):
        raise ValueError(f"Ukendt CLI: {cli_id}")

    existing = _UPDATE_JOBS.get(cli_id)
    if existing and existing.get("status") == "running" and time.time() - (existing.get("started_at") or 0) <= UPDATE_TIMEOUT_S + 30:
        return existing

    bin_path = _find_bin(cli_id)
    if not bin_path:
        raise ValueError(f"{cli_id} er ikke installeret")

    job: dict[str, Any] = {
        "cli_id": cli_id,
        "status": "running",
        "started_at": int(time.time()),
        "finished_at": None,
        "exit_code": None,
        "output": "",
    }
    _UPDATE_JOBS[cli_id] = job

    async def _runner() -> None:
        cmd = [bin_path, "update"]
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=os.environ.copy(),
            )
            chunks: list[str] = []
            assert proc.stdout is not None
            deadline = time.monotonic() + UPDATE_TIMEOUT_S
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise asyncio.TimeoutError
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=left)
                if not line:
                    break
                text = line.decode("utf-8", errors="replace")
                chunks.append(text)
                job["output"] = "".join(chunks)[-12000:]
            left = max(0.1, deadline - time.monotonic())
            rc = await asyncio.wait_for(proc.wait(), timeout=left)
            job["exit_code"] = rc
            job["status"] = "success" if rc == 0 else "error"
            _VERSION_CACHE.clear()
        except asyncio.TimeoutError:
            if proc and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=5)
            job["output"] = (job["output"] + f"\nTimeout: opdatering overskred {int(UPDATE_TIMEOUT_S)} sekunder og blev afbrudt.\n")[-12000:]
            job["exit_code"] = 124
            job["status"] = "error"
        except Exception as exc:
            job["output"] += f"\nFejl: {exc}\n"
            job["exit_code"] = 1
            job["status"] = "error"
        finally:
            job["finished_at"] = int(time.time())

    _UPDATE_TASKS[cli_id] = asyncio.create_task(_runner())
    return job


def _file_info(path: Path) -> tuple[bool, int | None]:
    if path.exists() and path.stat().st_size > 10:
        return True, int(path.stat().st_mtime)
    return False, None


def _account_row(acc: dict[str, Any]) -> dict[str, Any]:
    pid, info = acc["id"], accounts.FAMILIES[acc["family"]]
    ok, at = _file_info(accounts.login_file(pid))
    if not ok and acc["family"] == "grok":
        ok, at = _file_info(accounts.grok_api_key_file(pid))
        if not ok and accounts.logged_in(pid):
            ok, at = True, int(time.time())
    command = {"claude": "claude auth login", "codex": "codex login", "agy": "agy login", "grok": "grok login --device-auth"}[acc["family"]]
    paused = bool(acc.get("paused"))
    return {
        "id": "codex-1" if pid == "codex" else pid,
        "cli": acc["family"],
        "name": account_names.full(info["long"], pid),
        "own_name": account_names.own(pid),
        "who": accounts.who(pid),
        "color": accounts.color(pid),
        "subtitle": f"~/{acc['home']}",
        "logged_in": ok and not acc.get("removed"),
        "paused": paused,
        "listed": accounts.shown(acc),
        "updated_at": at,
        "detail": "Sat på pause" if paused else ("Login fundet" if ok else "Mangler login"),
        "login_cmd": accounts.shell(pid, command),
    }


def get_accounts_status(github: bool = True) -> list[dict[str, Any]]:
    """github=False springer GitHub over, som spørger på nettet og er langsom."""
    gh_ok = False
    gh_detail = "Ikke logget ind"
    gh_bin = _find_bin("gh") if github else None
    if gh_bin:
        rc, out = _run_quick([gh_bin, "auth", "status"], timeout=5)
        gh_ok = rc == 0
        if gh_ok:
            for line in out.splitlines():
                if "Logged in to" in line:
                    gh_detail = line.strip()
                    break
            else:
                gh_detail = "Logget ind"

    return [
        *(_account_row(a) for a in accounts.everyone()),
        {
            "id": "gh",
            "cli": "gh",
            "name": "GitHub CLI (gh)",
            "subtitle": "~/.config/gh",
            "logged_in": gh_ok,
            "updated_at": None,
            "detail": gh_detail,
            "login_cmd": "gh auth login",
        },
    ]
