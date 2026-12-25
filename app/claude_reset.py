"""Gemte nulstillinger hos Claude: hvad der ligger, og brug af én bestemt.

Kaldet er det, Claude Code selv har til kontoens nulstillinger, og svaret er set på en rigtig nulstilling 25/12-2026.
Det er ikke beskrevet offentligt og kan derfor ændre sig. Et svar, hubben ikke kender, regnes aldrig som brugt."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from typing import Any

import httpx

from app import accounts, usage_manager

API = "https://api.anthropic.com"
RENEW_S, READ_S, USE_S = 30, 15, 25  # tilsammen kortere end ét forsøg i reset_plan.py må vare
FRESH = 60  # så længe genbruges et svar. Anthropic afviser, hvis der spørges for tit
OLD = 6 * 3600  # så gammelt må svaret være, når der er lukket for opslag. Claude siger selv nej, hvis den er brugt imens


def _login(account: str) -> dict[str, Any]:
    return json.loads(accounts.login_file(account).read_text(encoding="utf-8")).get("claudeAiOauth") or {}


def _expired(login: dict[str, Any]) -> bool:
    return bool(login.get("expiresAt")) and login["expiresAt"] / 1000 < time.time() + 60


def _renew(account: str) -> None:
    """Lader Claude selv forny et udløbet login. /usage spørger ikke en model og bruger intet af kvoten."""
    env = accounts.environ(account, dict(os.environ))
    subprocess.run([usage_manager._find_bin("claude"), "-p", "/usage", "--no-session-persistence"], env=env, cwd="/tmp",
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=RENEW_S, check=False)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=USE_S)


async def _ask(account: str) -> httpx.Response | None:
    return await asyncio.wait_for(usage_manager.ask_claude(account, _login(account).get("accessToken") or ""), READ_S)


def _rows(block: Any) -> list[dict[str, Any]] | None:
    """None, når svaret ikke siger noget om nulstillinger. Det er ikke det samme som, at der ingen er."""
    if not isinstance(block, dict) or not isinstance(block.get("grants"), list) or not (block.get("eligible") or block["grants"]):
        return None
    rows = []
    for g in block["grants"]:
        if not isinstance(g, dict) or not re.fullmatch(r"[\w.-]{1,100}", str(g.get("id") or "")):
            continue
        start, end = (usage_manager._parse_expiry_value(g.get(k)) for k in ("starts_at", "ends_at"))
        left = usage_manager._safe_count(g.get("resets_left"))
        rows.append({"id": str(g["id"]), "left": left, "status": "available" if left and not (start and start[0] > time.time()) else "none",
                     "expiresAt": int(end[0]) if end else None, "usable": bool(g.get("usable_now")), "label": str(g.get("label") or "")[:120]})
    return rows


def _found(data: dict[str, Any], old: bool = False) -> dict[str, Any]:
    block = data.get("cedar_ember")
    rows = _rows(block)
    if old:  # om den kan bruges lige nu, ved kun et nyt svar
        rows = rows and [{**r, "usable": True} for r in rows]
    used = [w.get("utilization") or 0 for k in ("five_hour", "seven_day") if isinstance(w := data.get(k), dict)]
    return {"count": sum(r["left"] for r in rows or []), "rows": rows,
            "full": not old and (any(u >= 100 for u in used) or bool(isinstance(block, dict) and block.get("at_limit")))}


async def read(account: str, fresh: bool = False) -> dict[str, Any]:
    """Det, der ligger lige nu. full: en grænse er nået. fresh: et ældre svar duer ikke, for et forsøg kan være gået igennem."""
    usage_manager._load()
    seen = usage_manager.CLAUDE_SEEN.get(account)
    if not fresh and seen and time.time() - seen[0] < FRESH:
        return _found(seen[1])
    if renewed := _expired(_login(account)):
        await asyncio.to_thread(_renew, account)
    resp = await _ask(account)
    if resp is not None and resp.status_code == 401 and not renewed:
        await asyncio.to_thread(_renew, account)
        resp = await _ask(account)
    if resp is None or resp.status_code == 429:
        if seen and not fresh and time.time() - seen[0] < OLD:
            return _found(seen[1], old=True)
        raise RuntimeError("Claude har lukket for opslag en tid")
    if resp.status_code != 200:
        raise RuntimeError(f"Claude svarede {resp.status_code}")
    return _found(usage_manager.CLAUDE_SEEN[account][1])


def _org(account: str) -> str:
    base = (accounts.get(account) or {}).get("base")
    info = json.loads(((accounts.HOME if base else accounts.home(account)) / ".claude.json").read_text(encoding="utf-8"))
    org = str((info.get("oauthAccount") or {}).get("organizationUuid") or "")
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", org):
        raise RuntimeError("Kontoens organisation er ukendt")
    return org


async def use(account: str, grant: str, key: str, left: int) -> str:
    """"reset", eller "nothingToReset", når Claude siger, at intet blev brugt. Alt andet er en fejl, og så læses antallet igen."""
    org, token = _org(account), _login(account).get("accessToken") or ""
    usage_manager.CLAUDE_SEEN.pop(account, None)
    async with _client() as client:
        resp = await asyncio.wait_for(client.post(
            f"{API}/api/organizations/{org}/reset_rate_limits", json={"program": "cedar_ember", "grant_id": grant, "request_id": key},
            headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20", "anthropic-version": "2023-06-01",
                     "User-Agent": "claude-cli/2.1.358 (external, cli)", "anthropic-client-platform": "claude_code_cli", "x-organization-uuid": org}), USE_S)
    if resp.status_code != 200:
        raise RuntimeError(f"Claude svarede {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    if data.get("reset") is True:
        usage_manager.was_reset(account, data.get("cleared") or [])
        return "reset"
    if data.get("reset") is False and data.get("resets_left") == left:
        print(f"[AI-CLI-Hub] Claude nulstillede ikke: {data.get('result')} {data.get('reason')}", flush=True)
        return "nothingToReset"
    raise RuntimeError(f"Ukendt svar: {data.get('result')} {data.get('reason')}")
