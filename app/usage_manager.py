from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app import account_names, accounts

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
LOCAL_BIN = HOME / ".local" / "bin"

_USAGE_CACHE: tuple[float, dict[str, Any]] | None = None
_USAGE_TTL = 90  # 90 sek cache for hurtig indlæsning
_LAST_GOOD: dict[str, tuple[float, dict[str, Any]]] = {}
_KEEP_GOOD = 3600  # så længe vises de sidst kendte tal, når nye ikke kan hentes
_NO_ANSWER = "Tallene kunne ikke hentes lige nu"
_OPENAI_USAGE_URL = "https://chatgpt.com/#settings/Usage"
_CLAUDE_USAGE_URL = "https://claude.ai/settings/usage"


def _default_resets(*, supported: bool = False, manage_url: str | None = None) -> dict[str, Any]:
    return {
        "available": 0,
        "applicable": 0,
        "expires_at": None,
        "supported": supported,
        "can_trigger": False,
        "manage_url": manage_url,
    }


def _safe_count(val: Any) -> int:
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _grant_resets_left(g: dict[str, Any]) -> int:
    raw = next(
        (g[k] for k in ("resets_left", "resets_left_total", "remaining", "available_count") if g.get(k) is not None),
        None,
    )
    if raw is not None:
        return _safe_count(raw)
    return 1 if g.get("usable_now") else 0


def _parse_expiry_value(val: Any) -> tuple[float, str] | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        iso = _fmt_iso_from_epoch(val)
        return (float(val), iso) if iso else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (dt.timestamp(), s)
        except ValueError:
            try:
                num = float(s)
                iso = _fmt_iso_from_epoch(num)
                return (num, iso) if iso else None
            except ValueError:
                return None
    return None


def _extract_resets_expiry(obj: dict[str, Any]) -> str | None:
    for key in ("expires_at", "next_expiry", "next_expires_at", "expiry_at", "expire_at", "valid_until"):
        parsed = _parse_expiry_value(obj.get(key))
        if parsed:
            return parsed[1]
    for list_key in ("credits", "items", "grants"):
        items = obj.get(list_key)
        if not isinstance(items, list):
            continue
        found: list[tuple[float, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("expires_at", "expire_at", "expiry_at", "next_expiry", "valid_until"):
                parsed = _parse_expiry_value(item.get(key))
                if parsed:
                    found.append(parsed)
                    break
        if found:
            now = time.time()
            upcoming = [x for x in found if x[0] > now]
            pick = min(upcoming or found, key=lambda x: x[0])
            return pick[1]
    return None


def _parse_reset_credits(raw: Any, *, manage_url: str | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return _default_resets(supported=False, manage_url=manage_url)
    available = _safe_count(raw.get("available_count", raw.get("available")))
    raw_app = raw.get("applicable_available_count", raw.get("applicable"))
    applicable = available if raw_app is None else _safe_count(raw_app)
    return {
        "available": available,
        "applicable": applicable,
        "expires_at": _extract_resets_expiry(raw),
        "supported": True,
        "can_trigger": False,
        "manage_url": manage_url,
    }


def _parse_claude_resets(u: dict[str, Any]) -> dict[str, Any]:
    for key in ("limit_resets", "rate_limit_reset_credits", "reset_credits"):
        if isinstance(u.get(key), dict):
            return _parse_reset_credits(u[key], manage_url=_CLAUDE_USAGE_URL)

    ce = u.get("cedar_ember") if isinstance(u.get("cedar_ember"), dict) else None
    jt = u.get("juniper_tide") if isinstance(u.get("juniper_tide"), dict) else None

    if ce:
        grants = ce.get("grants") if isinstance(ce.get("grants"), list) else []
        available = 0
        applicable = 0
        expiries: list[tuple[float, str]] = []
        for g in grants:
            if not isinstance(g, dict):
                continue
            left = _grant_resets_left(g)
            if left <= 0:
                continue
            available += left
            if g.get("usable_now") or (ce.get("at_limit") and not g.get("paused") and not g.get("cooldown_until")):
                applicable += left
            for ek in ("ends_at", "expires_at", "expire_at", "expiry_at", "valid_until"):
                parsed = _parse_expiry_value(g.get(ek))
                if parsed:
                    expiries.append(parsed)
                    break
        if available > 0 or ce.get("eligible"):
            expiry = None
            if expiries:
                now = time.time()
                upcoming = [x for x in expiries if x[0] > now]
                expiry = min(upcoming or expiries, key=lambda x: x[0])[1]
            if not expiry:
                expiry = _extract_resets_expiry(ce)
            if not expiry:
                for k in ("weekly_resets_at", "cooldown_until"):
                    parsed = _parse_expiry_value(ce.get(k))
                    if parsed:
                        expiry = parsed[1]
                        break
            return {
                "available": available,
                "applicable": applicable if available > 0 else 0,
                "expires_at": expiry,
                "supported": True,
                "can_trigger": False,
                "manage_url": _CLAUDE_USAGE_URL,
                **({"own": True} if available and any(isinstance(g, dict) and g.get("id") for g in grants) else {}),  # hubben kan selv bruge den
            }

    if jt and jt.get("eligible") and jt.get("available"):
        cnt = max(1, _safe_count(jt.get("resets_per_week") or 1))
        expiry = None
        for k in ("expires_at", "weekly_resets_at", "next_available_at"):
            parsed = _parse_expiry_value(jt.get(k))
            if parsed:
                expiry = parsed[1]
                break
        return {
            "available": cnt,
            "applicable": cnt,
            "expires_at": expiry,
            "supported": True,
            "can_trigger": False,
            "manage_url": _CLAUDE_USAGE_URL,
        }

    if (ce and ce.get("ineligible_reason") == "surface") or (jt and jt.get("ineligible_reason") == "surface"):
        return {
            "available": 0,
            "applicable": 0,
            "expires_at": None,
            "supported": True,
            "can_trigger": False,
            "manage_url": _CLAUDE_USAGE_URL,
            "web_only": True,
        }

    return _default_resets(supported=False, manage_url=_CLAUDE_USAGE_URL)


def _find_bin(name: str) -> str:
    cand = LOCAL_BIN / name
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return shutil.which(name) or name


def _fmt_iso_from_epoch(ts: int | float | None) -> str | None:
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except Exception:
        return None


def _claude_model_limits(limits: Any, known: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grænser, der kun gælder én model. Claude melder dem i en liste med modellens navn."""
    out: list[dict[str, Any]] = []
    seen = {str(w.get("model") or "").lower() for w in known}
    for lim in limits if isinstance(limits, list) else []:
        scope = lim.get("scope") if isinstance(lim, dict) else None
        model = scope.get("model") if isinstance(scope, dict) else None
        name = str(model.get("display_name") or "").strip() if isinstance(model, dict) else ""
        used = lim.get("percent_precise", lim.get("percent")) if name else None
        if not isinstance(used, (int, float)) or name.lower() in seen:
            continue
        week = lim.get("group") != "session"
        used = min(100.0, max(0.0, round(float(used), 1)))
        out.append({
            "id": f"{'seven_day' if week else 'five_hour'}_{re.sub(r'[^a-z0-9]+', '_', name.lower())}",
            "label": f"{'7-dages' if week else '5-timers'} {name}",
            "model": name,
            "used_percent": used,
            "remaining_percent": round(100.0 - used, 1),
            "resets_at": lim.get("resets_at"),
        })
    return out


def most_used(sub: dict[str, Any], model: str = "") -> float:
    """Kontoens mest brugte grænse. En grænse for en anden model end den, der spørges om, tæller ikke."""
    windows = sub.get("windows") or []
    ml = (model or "").lower()
    if ml and str(sub.get("chat_provider") or "").startswith("agy"):
        # Antigravity har to adskilte puljer: Gemini og Claude/GPT. Orchestrator (Opus) trækker på begge.
        if "orchestrator" in ml and ("opus" in ml or "claude" in ml):
            pool = None
        else:
            pool = "claude" if any(k in ml for k in ("claude", "opus", "sonnet", "gpt")) else "gemini"
        if pool:
            scoped = [w for w in windows if pool in f"{w.get('id', '')} {w.get('label', '')}".lower()]
            if scoped:
                windows = scoped
    return max(
        (
            w["used_percent"]
            for w in windows
            if not w.get("model")
            or (ml and (ml in str(w["model"]).lower() or str(w["model"]).lower() in ml))
        ),
        default=0.0,
    )


# --- Claude: tal, der holder, også når der er lukket for opslag ---
# Anthropic afviser opslag i op til en time, hvis der spørges for tit. Claude melder selv forbruget ved hvert svar, så det bruges imens.

LAST_FILE = DATA_DIR / "usage_last.json"  # så en ny udgave af hubben ikke begynder uden tal
_HEARD: dict[str, dict[str, Any]] = {}  # det, Claude sidst selv meldte: {"at", "windows"}
_BLOCKED: dict[str, float] = {}  # må først spørge igen efter
CLAUDE_SEEN: dict[str, tuple[float, dict[str, Any]]] = {}  # sidste hele svar, også til claude_reset.py
_HEARD_FRESH = 300
_RESETS: dict[str, int] = {}  # tæller nulstillinger, så et opslag fra før en af dem ikke tæller
_loaded = False
_STATE_LOCK = threading.Lock()
_CHAT_STAT_LOCK = threading.Lock()
_CHAT_STAT_CACHE: dict[str, tuple[int, int, int, dict[str, dict[str, int]], dict[str, dict[str, int]]]] = {}


def _load() -> None:
    global _loaded
    with _STATE_LOCK:
        if _loaded:
            return
        _loaded = True
        try:
            data = json.loads(LAST_FILE.read_text(encoding="utf-8"))
            for acc, (at, sub) in data["good"].items():
                _LAST_GOOD.setdefault(acc, (float(at), sub))
            for acc, h in data["heard"].items():
                _HEARD.setdefault(acc, {"at": float(h["at"]), "windows": dict(h["windows"])})
            for acc, until in data["blocked"].items():
                _BLOCKED.setdefault(acc, float(until))
            for acc, (at, seen) in data["seen"].items():
                CLAUDE_SEEN.setdefault(acc, (float(at), dict(seen)))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # kun en hjælp. Uden den hentes tallene bare forfra


def _save() -> None:
    with _STATE_LOCK:
        tmp = LAST_FILE.with_name(f"{LAST_FILE.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        try:
            LAST_FILE.parent.mkdir(parents=True, exist_ok=True)
            seen = {
                a: (at, {k: d.get(k) for k in ("cedar_ember", "five_hour", "seven_day")})
                for a, (at, d) in list(CLAUDE_SEEN.items())
            }
            payload = json.dumps(
                {
                    "good": dict(_LAST_GOOD),
                    "heard": dict(_HEARD),
                    "blocked": dict(_BLOCKED),
                    "seen": seen,
                },
                ensure_ascii=False,
            )
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
                fh.write(payload)
            tmp.replace(LAST_FILE)
        except (OSError, TypeError, ValueError):
            pass
        finally:
            tmp.unlink(missing_ok=True)


def blocked_until(account: str) -> float:
    """0, når der gerne må spørges."""
    _load()
    until = _BLOCKED.get(account, 0)
    return until if until > time.time() else 0


async def ask_claude(account: str, token: str) -> httpx.Response | None:
    """Kontoens forbrug og nulstillinger. None, så længe Anthropic har lukket for opslag."""
    if blocked_until(account):
        return None
    before = _RESETS.get(account, 0)
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            "https://api.anthropic.com/api/oauth/usage?cedar_ember=1&at_wall=1",
            headers={
                "Authorization": f"Bearer {token}",
                "anthropic-beta": "oauth-2025-04-20",
                "User-Agent": "claude-cli/2.1.358 (external, cli)",
                "x-app": "cli",
            },
        )
    if resp.status_code == 429:
        wait = resp.headers.get("Retry-After") or ""
        _BLOCKED[account] = time.time() + (min(3600, max(30, int(wait))) if wait.isdigit() else 120)
        _save()
    elif resp.status_code == 200 and isinstance(resp.json(), dict):
        if _RESETS.get(account, 0) != before:
            return None  # tallene er fra før nulstillingen
        CLAUDE_SEEN[account] = (time.time(), resp.json())
    return resp


def claude_heard(account: str, info: dict[str, Any]) -> None:
    """Claude melder forbruget midt i et svar (rate_limit_event)."""
    found = {}
    for key, w in (info.get("unifiedWindows") or {}).items() if isinstance(info.get("unifiedWindows"), dict) else ():
        used = w.get("utilization") if isinstance(w, dict) else None
        if key in ("five_hour", "seven_day") and isinstance(used, (int, float)) and not isinstance(used, bool):
            at = w.get("resetsAt")
            found[key] = {"used": round(min(100.0, max(0.0, used * 100)), 1), "resets_at": _fmt_iso_from_epoch(at if isinstance(at, (int, float)) else None)}
    if found:
        _load()
        _HEARD[account] = {"at": time.time(), "windows": found}
        _save()


def _with_heard(s: dict[str, Any], at: float) -> tuple[dict[str, Any], float]:
    """Lægger det, Claude selv har meldt, oven på ældre tal."""
    heard = _HEARD.get(s["id"])
    if not heard or heard["at"] <= at:
        return s, at
    windows, new = [], dict(heard["windows"])
    for w in s.get("windows") or []:
        h = new.pop(w.get("id"), None)
        windows.append({**w, "used_percent": h["used"], "remaining_percent": round(100 - h["used"], 1), "resets_at": h["resets_at"]} if h else w)
    labels = {"five_hour": "5-timers kvote", "seven_day": "7-dages kvote"}
    first = [{"id": k, "label": labels[k], "used_percent": new[k]["used"], "remaining_percent": round(100 - new[k]["used"], 1), "resets_at": new[k]["resets_at"]} for k in labels if k in new]
    return {**s, "windows": first + windows}, heard["at"]


def _keep_last(subs: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """Svarer udbyderen ikke lige nu, vises de sidst kendte tal i stedet for en fejl."""
    out = []
    for s in subs:
        if s["status"] == "ok":
            _LAST_GOOD[s["id"]] = (now, s)
        elif s["status"] != "error":
            for known in (_LAST_GOOD, _HEARD, _BLOCKED, CLAUDE_SEEN):  # det næste login kan være en anden konto
                known.pop(s["id"], None)
        else:
            whole, old = _LAST_GOOD.get(s["id"]) or (0.0, s)
            old, at = _with_heard(old, whole)
            until = _BLOCKED.get(s["id"], 0)
            if at and (now - at < _KEEP_GOOD or now < until):
                s = {**s, "status": "ok", "error": None, "plan": old["plan"], "windows": old["windows"], "resets": old.get("resets", s.get("resets"))}
                if whole and now - whole >= _HEARD_FRESH and s["resets"]:  # antallet er ældre end tallene kan være
                    s["resets"] = {**s["resets"], "stale_since": int(whole)}
                    if s["resets"].get("own"):  # om den kan bruges lige nu, afgør udbyderen
                        s["resets"]["applicable"] = s["resets"]["available"]
                if s["id"] not in _HEARD or now - at >= _HEARD_FRESH:
                    s |= {"stale_since": int(at), **({"retry_at": int(until)} if until > now else {})}
        out.append(s)
    return out


def _pretty_claude_plan(sub: str | None, tier: str | None) -> str:
    if tier and "max_20x" in tier:
        return "Max 20x"
    if tier and "max_5x" in tier:
        return "Max 5x"
    if sub:
        return sub.capitalize()
    return "Claude"


async def _fetch_claude_account(
    acc_id: str,
    name: str,
    cred_path: Path,
    color: str,
    chat_provider: str,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": acc_id,
        "vendor": "Anthropic",
        "name": name,
        "plan": "Claude",
        "color": color,
        "chat_provider": chat_provider,
        "status": "unknown",
        "error": None,
        "windows": [],
        "resets": _default_resets(supported=False, manage_url=_CLAUDE_USAGE_URL),
    }
    if not cred_path.exists():
        base["status"] = "logged_out"
        base["error"] = "Ikke logget ind"
        return base

    try:
        data = json.loads(cred_path.read_text(encoding="utf-8"))
        oauth = data.get("claudeAiOauth") or {}
        tok = oauth.get("accessToken")
        base["plan"] = _pretty_claude_plan(oauth.get("subscriptionType"), oauth.get("rateLimitTier"))
        if not tok:
            base["status"] = "expired"
            base["error"] = "Kontoen er ikke logget ind."
            return base
    except Exception:
        base["status"] = "error"
        base["error"] = _NO_ANSWER
        return base

    try:
        resp = await ask_claude(chat_provider, tok)
        if resp is None:
            base["status"] = "error"
            base["error"] = _NO_ANSWER
            return base
        if resp.status_code in (401, 403):
            base["status"] = "expired"
            base["error"] = "Login er udløbet. Log ind igen for at se forbruget."
            return base
        if resp.status_code != 200:
            base["status"] = "error"
            base["error"] = _NO_ANSWER
            return base

        u = resp.json()
        windows: list[dict[str, Any]] = []
        mapping = [
            ("five_hour", "5-timers kvote"),
            ("seven_day", "7-dages kvote"),
            ("seven_day_sonnet", "7-dages Sonnet"),
            ("seven_day_opus", "7-dages Opus"),
        ]
        for key, label in mapping:
            w = u.get(key)
            if isinstance(w, dict) and w.get("utilization") is not None:
                used = round(float(w.get("utilization_precise", w.get("utilization"))), 1)
                windows.append({
                    "id": key,
                    "label": label,
                    "used_percent": min(100.0, max(0.0, used)),
                    "remaining_percent": round(max(0.0, 100.0 - used), 1),
                    "resets_at": w.get("resets_at"),
                    **({"model": label.split()[-1]} if key in ("seven_day_sonnet", "seven_day_opus") else {}),
                })
        base["windows"] = windows + _claude_model_limits(u.get("limits"), windows)
        base["resets"] = _parse_claude_resets(u)
        base["status"] = "ok"
        return base
    except Exception:
        base["status"] = "error"
        base["error"] = _NO_ANSWER
        return base


async def _fetch_codex_account(
    acc_id: str,
    name: str,
    auth_path: Path,
    color: str,
    chat_provider: str,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": acc_id,
        "vendor": "OpenAI",
        "name": name,
        "plan": "ChatGPT",
        "color": color,
        "chat_provider": chat_provider,
        "status": "unknown",
        "error": None,
        "windows": [],
        "resets": _default_resets(supported=True, manage_url=_OPENAI_USAGE_URL),
    }
    if not auth_path.exists():
        base["status"] = "logged_out"
        base["error"] = "Ikke logget ind"
        return base

    try:
        data = json.loads(auth_path.read_text(encoding="utf-8"))
        tokens = data.get("tokens") or {}
        tok = tokens.get("access_token")
        acc_header = tokens.get("account_id")
        if not tok:
            base["status"] = "expired"
            base["error"] = "Kontoen er ikke logget ind."
            return base
    except Exception:
        base["status"] = "error"
        base["error"] = _NO_ANSWER
        return base

    headers = {"Authorization": f"Bearer {tok}", "User-Agent": "codex-cli/0.179.0"}
    if acc_header:
        headers["ChatGPT-Account-Id"] = acc_header

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://chatgpt.com/backend-api/wham/usage", headers=headers)
        if resp.status_code in (401, 403):
            base["status"] = "expired"
            base["error"] = "Login er udløbet. Log ind igen for at se forbruget."
            return base
        if resp.status_code != 200:
            base["status"] = "error"
            base["error"] = _NO_ANSWER
            return base

        u = resp.json()
        plan = u.get("plan_type") or "ChatGPT"
        base["plan"] = str(plan).capitalize()
        rl = u.get("rate_limit") or {}
        windows: list[dict[str, Any]] = []
        for key, fallback_label in (("primary_window", "5-timers kvote"), ("secondary_window", "7-dages kvote")):
            w = rl.get(key)
            if isinstance(w, dict) and w.get("used_percent") is not None:
                secs = int(w.get("limit_window_seconds") or 0)
                if secs == 18000:
                    label = "5-timers kvote"
                elif secs == 604800:
                    label = "7-dages kvote"
                else:
                    label = fallback_label
                used = round(float(w["used_percent"]), 1)
                windows.append({
                    "id": key,
                    "label": label,
                    "used_percent": min(100.0, max(0.0, used)),
                    "remaining_percent": round(max(0.0, 100.0 - used), 1),
                    "resets_at": _fmt_iso_from_epoch(w.get("reset_at")),
                })
        base["windows"] = windows
        rc = u.get("rate_limit_reset_credits")
        if isinstance(rc, dict):
            base["resets"] = _parse_reset_credits(rc, manage_url=_OPENAI_USAGE_URL)
        base["status"] = "ok"
        return base
    except Exception:
        base["status"] = "error"
        base["error"] = _NO_ANSWER
        return base


def _fetch_agy_usage_sync(account: str = "agy", name: str = "Antigravity CLI (agy)") -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": account,
        "vendor": "Google",
        "name": name,
        "plan": "Antigravity",
        "color": accounts.color(account),
        "chat_provider": account,
        "status": "unknown",
        "error": None,
        "windows": [],
        "resets": _default_resets(supported=False, manage_url=None),
    }
    token_file = accounts.login_file(account)
    if not token_file.exists():
        base["status"] = "logged_out"
        base["error"] = "Ikke logget ind"
        return base

    agy_bin = _find_bin("agy")
    try:
        proc = subprocess.run([agy_bin, *accounts.args(account), "usage"], capture_output=True, text=True, timeout=12, env=accounts.environ(account, os.environ.copy()))
        if proc.returncode != 0:
            login = re.search(r"\b(log ?in|logged|sign ?in|unauth\w*|credentials?|401|403)\b", f"{proc.stderr} {proc.stdout}", re.I)
            base["status"] = "expired" if login else "error"
            base["error"] = "Login er udløbet. Log ind igen for at se forbruget." if login else _NO_ANSWER
            return base

        windows: list[dict[str, Any]] = []
        for line in proc.stdout.splitlines():
            parts = [p.strip() for p in line.split("\t")]
            if len(parts) < 3:
                continue
            group, metric, pct_str = parts[0], parts[1], parts[2]
            reset_iso = parts[3] if len(parts) >= 4 and parts[3] else None
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", pct_str)
            if not m:
                continue
            val = float(m.group(1))
            if "remaining" in metric.lower():
                remaining = min(100.0, max(0.0, val))
                used = round(100.0 - remaining, 1)
            else:
                used = min(100.0, max(0.0, val))
                remaining = round(100.0 - used, 1)
            short_metric = "5-timers" if "five hour" in metric.lower() else ("Uge-kvote" if "weekly" in metric.lower() else metric)
            short_group = "Gemini" if "gemini" in group.lower() else ("Claude/GPT" if "claude" in group.lower() else group)
            windows.append({
                "id": f"{short_group.lower()}-{short_metric.lower()}",
                "label": f"{short_group} · {short_metric}",
                "used_percent": used,
                "remaining_percent": remaining,
                "resets_at": reset_iso,
            })
        base["windows"] = windows
        base["status"] = "ok"
        return base
    except Exception:
        base["status"] = "error"
        base["error"] = _NO_ANSWER
        return base


def _fetch_grok_usage_sync(account: str = "grok", name: str = "Grok (xAI)") -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": account,
        "vendor": "xAI",
        "name": name,
        "plan": "Grok Build",
        "color": accounts.color(account),
        "chat_provider": account,
        "status": "unknown",
        "error": None,
        "windows": [],
        "resets": _default_resets(supported=False, manage_url=None),
    }
    if not accounts.logged_in(account):
        base["status"] = "logged_out"
        base["error"] = "Ikke logget ind"
        return base
    has_oauth = False
    try:
        has_oauth = accounts.login_file(account).stat().st_size > 10
    except OSError:
        pass
    if not has_oauth and accounts.grok_api_key(account):
        base["plan"] = "xAI API-nøgle"
        base["status"] = "ok"
        return base
    grok_bin = _find_bin("grok")
    if not grok_bin:
        base["status"] = "error"
        base["error"] = _NO_ANSWER
        return base
    try:
        proc = subprocess.run([grok_bin, "usage", "--json"], capture_output=True, text=True, timeout=10, env=accounts.environ(account, os.environ.copy()))
        if proc.returncode != 0:
            login = re.search(r"\b(not signed in|log ?in|sign ?in|unauth\w*|401|403)\b", f"{proc.stderr} {proc.stdout}", re.I)
            base["status"] = "expired" if login else "ok"
            base["error"] = "Login er udløbet. Log ind igen for at se forbruget." if login else None
            return base
        data = json.loads(proc.stdout or "{}")
        windows: list[dict[str, Any]] = []
        raw_windows = data.get("windows") or data.get("limits") or []
        if isinstance(raw_windows, dict):
            raw_windows = [{"id": k, **(v if isinstance(v, dict) else {"used_percent": v})} for k, v in raw_windows.items()]
        for w in raw_windows if isinstance(raw_windows, list) else []:
            if not isinstance(w, dict):
                continue
            pct = w.get("used_percent", w.get("usedPercent", w.get("utilization")))
            if pct is None:
                continue
            used = round(min(100.0, max(0.0, float(pct))), 1)
            windows.append({
                "id": str(w.get("id") or w.get("name") or f"w{len(windows)}"),
                "label": str(w.get("label") or w.get("name") or "Kvote"),
                "used_percent": used,
                "remaining_percent": round(100.0 - used, 1),
                "resets_at": w.get("resets_at") or w.get("resetsAt") or w.get("reset_at"),
            })
        if data.get("plan"):
            base["plan"] = str(data["plan"])
        base["windows"] = windows
        base["status"] = "ok"
        return base
    except Exception:
        base["status"] = "ok"
        return base


def _model_bucket(provider: str, model: str) -> str:
    """Samler varianter af samme model (fx claude-sonnet-5-6 og claude-sonnet-5-5) under én nøgle til statistik."""
    fam = accounts.family(provider) if provider else "ukendt"
    m = re.sub(r"\[.*\]$", "", (model or "").strip().lower())
    if not m or m == "<synthetic>":
        return ""
    if fam == "claude":
        for k in ("opus", "sonnet", "haiku", "fable"):
            if k in m:
                return f"claude:{k}"
        return f"claude:{m}"
    if fam == "agy":
        if "orchestrator" in m and ("opus" in m or "claude" in m):
            return "agy:orchestrator-opus"
        if "orchestrator" in m and "neon" in m:
            return "agy:orchestrator-neon"
        if "orchestrator" in m:
            return "agy:orchestrator-carbon"
        if "claude-opus" in m or ("opus" in m and "claude" in m):
            return "agy:claude-opus"
        if "claude-sonnet" in m or ("sonnet" in m and "claude" in m):
            return "agy:claude-sonnet"
        for k in ("neon", "carbon", "helium", "hydrogen", "argon"):
            if k in m:
                return f"agy:{k}"
        return f"agy:{m}"
    if fam == "codex":
        for k in ("astra", "sol", "terra", "luna", "mini", "nano"):
            if k in m:
                return f"codex:{k}"
        return "codex:default"
    if fam == "grok":
        return f"grok:{m}"
    if fam == "ollama":
        return f"ollama:{m.split(':')[0]}"
    return f"{fam}:{m}"


def _parse_chat_file_stats(f: Path) -> tuple[int, dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    c = json.loads(f.read_text(encoding="utf-8"))
    msgs = c.get("messages", [])
    before: dict[str, int] = {}
    file_prov: dict[str, dict[str, int]] = {}
    file_model: dict[str, dict[str, int]] = {}
    for m in msgs:
        if m.get("role") == "assistant":
            p = m.get("provider") or "ukendt"
            u = m.get("usage") or {}
            in_t = int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
            out_t = int(u.get("output_tokens") or 0)
            think_t = int(u.get("thinking_tokens") or 0)
            raw_total = int(u.get("total_tokens") or 0) or (in_t + out_t + think_t)
            if p.startswith("codex") or u.get("total_tokens") or (p == "ollama" and m.get("surface") != "chat"):
                skey = f"{p}:{m.get('sid') or ''}"
                prev = before.get(skey, 0)
                delta = raw_total - prev if raw_total >= prev else raw_total
                before[skey] = raw_total
            else:
                delta = raw_total
            st = file_prov.setdefault(p, {"turns": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
            st["turns"] += 1
            st["input_tokens"] += int(u.get("input_tokens") or 0)
            st["output_tokens"] += out_t
            st["total_tokens"] += max(0, delta)
            bkey = _model_bucket(p, str(m.get("model") or ""))
            if bkey:
                bm = file_model.setdefault(bkey, {"turns": 0, "total_tokens": 0, "output_tokens": 0})
                bm["turns"] += 1
                bm["total_tokens"] += max(0, delta)
                bm["output_tokens"] += out_t
    return len(msgs), file_prov, file_model


def _local_chat_stats() -> dict[str, Any]:
    chats_dir = DATA_DIR / "chats"
    total_chats = 0
    total_msgs = 0
    by_provider: dict[str, dict[str, int]] = {}
    by_model: dict[str, dict[str, int]] = {}
    seen_keys: set[str] = set()
    if chats_dir.exists():
        for f in chats_dir.glob("*.json"):
            key = str(f)
            try:
                st_res = f.stat()
                sig = (st_res.st_mtime_ns, st_res.st_size)
                with _CHAT_STAT_LOCK:
                    cached = _CHAT_STAT_CACHE.get(key)
                if cached and cached[0] == sig[0] and cached[1] == sig[1]:
                    msg_cnt, file_prov, file_model = cached[2], cached[3], cached[4]
                else:
                    msg_cnt, file_prov, file_model = _parse_chat_file_stats(f)
                    with _CHAT_STAT_LOCK:
                        _CHAT_STAT_CACHE[key] = (sig[0], sig[1], msg_cnt, file_prov, file_model)
                seen_keys.add(key)
                total_chats += 1
                total_msgs += msg_cnt
                for p, pst in file_prov.items():
                    dst = by_provider.setdefault(p, {"turns": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
                    dst["turns"] += pst["turns"]
                    dst["input_tokens"] += pst["input_tokens"]
                    dst["output_tokens"] += pst["output_tokens"]
                    dst["total_tokens"] += pst["total_tokens"]
                for bkey, bm in file_model.items():
                    dst_m = by_model.setdefault(bkey, {"turns": 0, "total_tokens": 0, "output_tokens": 0, "avg_tokens": 0})
                    dst_m["turns"] += bm["turns"]
                    dst_m["total_tokens"] += bm["total_tokens"]
                    dst_m["output_tokens"] += bm["output_tokens"]
            except Exception:
                continue
    with _CHAT_STAT_LOCK:
        for stale in [k for k in _CHAT_STAT_CACHE if k not in seen_keys]:
            _CHAT_STAT_CACHE.pop(stale, None)
    for bm in by_model.values():
        bm["avg_tokens"] = round(bm["total_tokens"] / bm["turns"]) if bm["turns"] else 0
    return {"total_chats": total_chats, "total_messages": total_msgs, "by_provider": by_provider, "by_model": by_model}


def _pick_recommendation(subs: list[dict[str, Any]]) -> dict[str, Any] | None:
    candidates: list[tuple[float, dict[str, Any]]] = []
    for s in subs:
        if s.get("status") != "ok" or not s.get("windows"):
            continue
        max_used = most_used(s)
        candidates.append((max_used, s))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    best_used, best = candidates[0]
    return {
        "id": best["id"],
        "name": best["name"],
        "chat_provider": best["chat_provider"],
        "max_used_percent": best_used,
        "remaining_percent": round(100.0 - best_used, 1),
    }


def forget() -> None:
    global _USAGE_CACHE
    _USAGE_CACHE = None


def was_reset(account: str, cleared: list[str]) -> None:
    """Retter de sidst kendte tal efter en nulstilling, så de gamle ikke vises, hvis nye ikke kan hentes lige med det samme."""
    forget()
    _load()
    CLAUDE_SEEN.pop(account, None)
    _RESETS[account] = _RESETS.get(account, 0) + 1
    if not (last := _LAST_GOOD.get(account)):
        return
    s, r = last[1], last[1].get("resets") or {}
    windows = [{**w, "used_percent": 0.0, "remaining_percent": 100.0, **({"resets_at": None} if w["id"] == "five_hour" else {})} if w.get("id") in cleared else w for w in s["windows"]]
    _HEARD.pop(account, None)  # meldt før nulstillingen
    _LAST_GOOD[account] = (time.time(), {**s, "windows": windows, "resets": {**r, **{k: max(0, _safe_count(r.get(k)) - 1) for k in ("available", "applicable")}}})
    _save()


def _fetch_account(acc: dict[str, Any]) -> Any:
    pid, fam = acc["id"], acc["family"]
    name = account_names.full(accounts.FAMILIES[fam]["long"], pid)
    if fam == "claude":
        return _fetch_claude_account(pid, name, accounts.login_file(pid), accounts.color(pid), pid)
    if fam == "codex":
        return _fetch_codex_account("codex-1" if pid == "codex" else pid, name, accounts.login_file(pid), accounts.color(pid), pid)
    if fam == "grok":
        return asyncio.to_thread(_fetch_grok_usage_sync, pid, name)
    return asyncio.to_thread(_fetch_agy_usage_sync, pid, name)


async def get_usage_overview(force_refresh: bool = False) -> dict[str, Any]:
    global _USAGE_CACHE
    now = time.time()
    if not force_refresh and _USAGE_CACHE and (now - _USAGE_CACHE[0] < _USAGE_TTL):
        return _USAGE_CACHE[1]

    before = dict(_RESETS)
    results = await asyncio.gather(
        *(_fetch_account(a) for a in accounts.listed()),
    )
    results = [{**s, "status": "error"} if s["status"] == "ok" and _RESETS.get(s["id"], 0) != before.get(s["id"], 0) else s for s in results]
    _load()
    subs = _keep_last(list(results), now)
    _save()
    payload = {
        "updated_at": int(now),
        "subscriptions": subs,
        "recommended": _pick_recommendation(subs),
        "local_stats": await asyncio.to_thread(_local_chat_stats),
    }
    _USAGE_CACHE = (now, payload)
    return payload
