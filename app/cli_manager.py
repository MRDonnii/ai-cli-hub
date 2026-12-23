from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

from app import account_names
from app.self_update import _parse_version

HOME = Path(os.environ.get("HOME", "/home/aihub"))
LOCAL_BIN = HOME / ".local" / "bin"

_VERSION_CACHE: dict[str, tuple[float, str | None]] = {}
_CACHE_TTL = 600  # 10 minutter

_UPDATE_JOBS: dict[str, dict[str, Any]] = {}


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


async def get_cli_status(force_refresh: bool = False) -> list[dict[str, Any]]:
    if force_refresh:
        _VERSION_CACHE.clear()

    claude_bin = _find_bin("claude")
    codex_bin = _find_bin("codex")
    agy_bin = _find_bin("agy")
    gh_bin = _find_bin("gh")

    async def version(path: str | None) -> str | None:
        rc, out = await asyncio.to_thread(_run_quick, [path, "--version"]) if path else (1, "")
        return _version(out) if rc == 0 else None

    claude_ver, codex_ver, agy_ver, gh_ver = [await version(b) for b in (claude_bin, codex_bin, agy_bin, gh_bin)]

    claude_latest, codex_latest = await asyncio.gather(
        _fetch_npm_dist_tag("@anthropic-ai/claude-code", _claude_channel()),
        _fetch_npm_dist_tag("@openai/codex", "latest"),
    )

    return [
        {
            "id": "claude",
            "name": "Claude Code",
            "vendor": "Anthropic",
            "installed": bool(claude_bin),
            "path": claude_bin,
            "version": claude_ver,
            "latest": claude_latest,
            "update_available": _newer(claude_latest, claude_ver),
            "can_update": bool(claude_bin),
            "job": _UPDATE_JOBS.get("claude"),
        },
        {
            "id": "codex",
            "name": "Codex CLI (GPT)",
            "vendor": "OpenAI",
            "installed": bool(codex_bin),
            "path": codex_bin,
            "version": codex_ver,
            "latest": codex_latest,
            "update_available": _newer(codex_latest, codex_ver),
            "can_update": bool(codex_bin),
            "job": _UPDATE_JOBS.get("codex"),
        },
        {
            "id": "agy",
            "name": "Antigravity CLI (agy)",
            "vendor": "Google",
            "installed": bool(agy_bin),
            "path": agy_bin,
            "version": agy_ver,
            "latest": None,
            "update_available": False,
            "can_update": bool(agy_bin),
            "job": _UPDATE_JOBS.get("agy"),
        },
        {
            "id": "gh",
            "name": "GitHub CLI (gh)",
            "vendor": "GitHub",
            "installed": bool(gh_bin),
            "path": gh_bin,
            "version": gh_ver,
            "latest": None,
            "update_available": False,
            "can_update": False,
            "job": _UPDATE_JOBS.get("gh"),
        },
    ]


async def start_cli_update(cli_id: str) -> dict[str, Any]:
    if cli_id not in ("claude", "codex", "agy"):
        raise ValueError(f"Ukendt CLI: {cli_id}")

    existing = _UPDATE_JOBS.get(cli_id)
    if existing and existing.get("status") == "running":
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
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=os.environ.copy(),
            )
            chunks: list[str] = []
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace")
                chunks.append(text)
                job["output"] = "".join(chunks)[-12000:]
            rc = await proc.wait()
            job["exit_code"] = rc
            job["status"] = "success" if rc == 0 else "error"
            _VERSION_CACHE.clear()
        except Exception as exc:
            job["output"] += f"\nFejl: {exc}\n"
            job["exit_code"] = 1
            job["status"] = "error"
        finally:
            job["finished_at"] = int(time.time())

    asyncio.create_task(_runner())
    return job


def _file_info(path: Path) -> tuple[bool, int | None]:
    if path.exists() and path.stat().st_size > 10:
        return True, int(path.stat().st_mtime)
    return False, None


def get_accounts_status(github: bool = True) -> list[dict[str, Any]]:
    """github=False springer GitHub over, som spørger på nettet og er langsom."""
    claude_jt_ok, claude_jt_ts = _file_info(HOME / ".claude" / ".credentials.json")
    claude_secondary_ok, claude_secondary_ts = _file_info(HOME / ".claude-secondary" / ".credentials.json")
    codex_1_ok, codex_1_ts = _file_info(HOME / ".codex" / "auth.json")
    codex_2_ok, codex_2_ts = _file_info(HOME / ".codex-secondary" / "auth.json")
    agy_ok, agy_ts = _file_info(HOME / ".gemini" / "antigravity-cli" / "antigravity-oauth-token")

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
        {
            "id": "claude-primary",
            "cli": "claude",
            "name": account_names.full("Claude Code", "claude-primary"),
            "own_name": account_names.own("claude-primary"),
            "subtitle": "~/.claude",
            "logged_in": claude_jt_ok,
            "updated_at": claude_jt_ts,
            "detail": "Credentials fundet" if claude_jt_ok else "Mangler login",
            "login_cmd": "unset CLAUDE_CONFIG_DIR CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; claude auth login",
        },
        {
            "id": "claude-secondary",
            "cli": "claude",
            "name": account_names.full("Claude Code", "claude-secondary"),
            "own_name": account_names.own("claude-secondary"),
            "subtitle": "~/.claude-secondary",
            "logged_in": claude_secondary_ok,
            "updated_at": claude_secondary_ts,
            "detail": "Credentials fundet" if claude_secondary_ok else "Mangler login",
            "login_cmd": f"unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; CLAUDE_CONFIG_DIR={HOME}/.claude-secondary claude auth login",
        },
        {
            "id": "codex-1",
            "cli": "codex",
            "name": account_names.full("Codex / GPT", "codex"),
            "own_name": account_names.own("codex"),
            "subtitle": "~/.codex",
            "logged_in": codex_1_ok,
            "updated_at": codex_1_ts,
            "detail": "auth.json fundet" if codex_1_ok else "Mangler login",
            "login_cmd": "codex login",
        },
        {
            "id": "codex-2",
            "cli": "codex",
            "name": account_names.full("Codex / GPT", "codex-2"),
            "own_name": account_names.own("codex-2"),
            "subtitle": "~/.codex-secondary",
            "logged_in": codex_2_ok,
            "updated_at": codex_2_ts,
            "detail": "auth.json fundet" if codex_2_ok else "Mangler login",
            "login_cmd": f"CODEX_HOME={HOME}/.codex-secondary codex login",
        },
        {
            "id": "agy",
            "cli": "agy",
            "name": "Antigravity CLI (agy)",
            "subtitle": "~/.gemini/antigravity-cli",
            "logged_in": agy_ok,
            "updated_at": agy_ts,
            "detail": "OAuth-token fundet" if agy_ok else "Mangler login",
            "login_cmd": "agy login",
        },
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
