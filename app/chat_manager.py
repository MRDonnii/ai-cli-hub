from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, AsyncGenerator, Callable

from app import media, usage_manager
from app import changes as file_changes
from app import account_names, accounts, afvist, agy_helpers, branch, claude_live, compact_advice, filer, flow, handover, ollama_manager, plain_text, programs, push, ram_guard, smart, spar, speech, spoerg, sprog, usage_manager
from app.context_use import ContextUse
from app.helpers import Helpers
from app.ollama_chat import OllamaError
from app.skills_manager import resolve_skills_for_prompt

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
CHATS_DIR = DATA_DIR / "chats"
UPLOADS_DIR = DATA_DIR / "uploads"
PROJECTS_FILE = DATA_DIR / "chat_projects.json"
LOCAL_BIN = HOME / ".local" / "bin"

DEFAULT_CHAT_PROJECTS: list[dict[str, Any]] = [
    {"id": "general", "name": "Generelt", "icon": "💬", "color": "#94a3b8", "cwd": str(HOME / "projects"), "instructions": ""},
]


def list_chat_projects() -> list[dict[str, Any]]:
    """Rejser filer.FilFejl, hvis listen er der, men ikke kan læses. En tom liste ville se ud, som om projekterne var slettet."""
    return filer.read(PROJECTS_FILE, DEFAULT_CHAT_PROJECTS)


def edit_chat_projects() -> Any:
    """Ret i listen, og den gemmes bagefter. Kun til "with"."""
    return filer.edit(PROJECTS_FILE, DEFAULT_CHAT_PROJECTS)


def upsert_chat_project(
    name: str,
    icon: str = "📁",
    color: str = "#60a5fa",
    cwd: str = "",
    instructions: str = "",
    project_id: str | None = None,
) -> dict[str, Any]:
    with edit_chat_projects() as items:
        for p in items:
            if project_id and p["id"] == project_id:
                p["name"] = name.strip() or p["name"]
                p["icon"] = (icon or "📁").strip()[:4]
                p["color"] = color or "#60a5fa"
                p["cwd"] = cwd or p.get("cwd", str(HOME / "projects"))
                p["instructions"] = instructions.strip()
                return p
        pid = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")[:24] or secrets.token_hex(3)
        existing_ids = {p["id"] for p in items}
        if pid in existing_ids:
            pid = f"{pid}-{secrets.token_hex(2)}"
        item = {
            "id": pid,
            "name": name.strip() or "Nyt projekt",
            "icon": (icon or "📁").strip()[:4],
            "color": color or "#60a5fa",
            "cwd": cwd or str(HOME / "projects"),
            "instructions": instructions.strip(),
        }
        items.append(item)
        return item


def reorder_chat_projects(order: list[str]) -> list[dict[str, Any]]:
    with edit_chat_projects() as items:
        at = {pid: i for i, pid in enumerate(dict.fromkeys(order))}
        items.sort(key=lambda p: at.get(p["id"], len(at)))  # dem, der ikke er nævnt, bliver stående efter de andre
        return items


def delete_chat_project(project_id: str) -> bool:
    from app import sources

    gone = [p for p in list_chat_projects() if p["id"] == project_id]
    if not gone:
        return False
    sources.hide("projects", [k for p in gone for k in p.get("sources") or []])
    with edit_chat_projects() as items:
        items[:] = [p for p in items if p["id"] != project_id]
    # Flyt evt. chats i dette projekt til "uden projekt"
    if CHATS_DIR.exists():
        for f in CHATS_DIR.glob("*.json"):
            try:
                with CHAT_LOCK:
                    c = json.loads(f.read_text(encoding="utf-8"))
                    if c.get("project_id") == project_id:
                        c["project_id"] = ""
                        c["project_manual"] = True  # brugerens valg, så synkroniseringen ikke lægger den et nyt sted
                        _save_chat(c)
            except Exception:
                continue
    return True

_MODELS_CACHE: tuple[float, dict[str, Any]] | None = None
_MODELS_TTL = 600
_MODELS_FILE = DATA_DIR / "models.json"  # de sidst hentede lister, så siden aldrig venter på dem
_MODELS_LOCK = threading.Lock()
_MODELS_THREAD: threading.Thread | None = None
_RUNNING_PROCS: dict[str, asyncio.subprocess.Process] = {}
_ACTIVE_RUNS: dict[str, dict[str, Any]] = {}
RUN_HELPERS: dict[str, Helpers] = {}
_RUN_TASKS: dict[str, asyncio.Task[Any]] = {}
_RUN_SUBSCRIBERS: dict[str, list[asyncio.Queue[str | None]]] = {}


def get_active_run(chat_id: str) -> dict[str, Any] | None:
    return _ACTIVE_RUNS.get(chat_id)


def is_running(chat_id: str) -> bool:
    """Også når det er den forrige udgave af hubben, der er ved at gøre svaret færdigt."""
    return chat_id in _RUNNING_PROCS or chat_id in _ACTIVE_RUNS or chat_id in handover.runs_elsewhere()


def is_busy(chat_id: str) -> bool:
    """Som is_running, men også når svaret er færdigt, og den forrige udgaves agenter stadig arbejder i samtalen."""
    return is_running(chat_id) or chat_id in handover.behind()


def asked_by(chat_id: str) -> str:
    """Gæsten bag det, der arbejdes på i samtalen. Tom, når det er ejeren."""
    run, live = _ACTIVE_RUNS.get(chat_id), claude_live.live_of(chat_id)
    return str(run.get("guest") or "") if run else live.guest if live else ""


def active_here() -> list[str]:
    """Samtaler, denne udgave af hubben selv svarer i lige nu."""
    return list(_ACTIVE_RUNS)


async def stop_runs() -> None:
    """Når hubben lukkes: gem det, der er skrevet indtil nu. Den næste hub fortsætter arbejdet, ikke denne."""
    handover.leave()
    ids = list(_RUN_TASKS)
    for cid in ids:
        _ACTIVE_RUNS.get(cid, {})["closing"] = True  # så der ikke kommer til at stå, at brugeren stoppede det
    if ids:
        await asyncio.wait([asyncio.ensure_future(cancel_and_wait(cid)) for cid in ids], timeout=5)
    await programs.stopped(programs.GRACE_S + 1)


def get_active_runs_summary(elsewhere: bool = True) -> list[dict[str, Any]]:
    now = time.time()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cid, r in list(_ACTIVE_RUNS.items()):
        seen.add(cid)
        title = cid
        try:
            c = load_chat(cid)
            if c and c.get("title"):
                title = str(c["title"])
        except Exception:
            pass
        out.append({
            "chat_id": cid,
            "title": title,
            "provider": r.get("provider", ""),
            "model": r.get("model", ""),
            "status": r.get("status", "Arbejder..."),
            "step_count": len(r.get("tasks") or []),
            "elapsed_s": max(0, int(now - float(r.get("started_at") or now))),
            "ask": spoerg.waiting(cid),
            "guest": r.get("guest") or "",
        })
    # Spurgt om i Claude-appen: der er intet svar i gang i hubben, men den nye udgave skal sende svaret hertil under et skift.
    for cid in spoerg.waiting_chats():
        if cid not in seen:
            seen.add(cid)
            out.append({"chat_id": cid, "title": cid, "provider": "", "model": "", "status": spoerg.WAIT, "step_count": 0, "elapsed_s": 0, "ask": spoerg.waiting(cid)})
    for cid in list(_RUNNING_PROCS.keys()):
        if cid not in seen:
            out.append({
                "chat_id": cid,
                "title": cid,
                "provider": "",
                "model": "",
                "status": "Arbejder...",
                "step_count": 0,
                "elapsed_s": 0,
            })
    if elsewhere:
        out.extend(r for cid, r in list(handover.runs_elsewhere().items()) if cid not in seen)
    return out


def _classify_tool_step(name: str, detail: str = "") -> tuple[str, str, str]:
    name = (name or "").removeprefix("mcp__rum__")
    low = f"{name or ''} {detail or ''}".lower()
    if any(k in low for k in ("bash", "run_command", "command_execution", "shell", "terminal")):
        return ("💻", "Kører kommando", "Kører kommando...")
    if any(k in low for k in ("read_file", "file_read", "view_file")) or (name or "").lower() == "read":
        return ("📄", "Læser fil", "Læser filer...")
    if any(k in low for k in ("edit_file", "write_file", "file_change", "edit", "write", "replace", "patch")):
        return ("✏️", "Redigerer fil", "Redigerer kode...")
    if any(k in low for k in ("grep", "glob", "search", "find", "webfetch")):
        return ("🔍", "Søger", "Søger i kode og data...")
    if (name or "").lower().startswith("mcp") or "ha_" in low or "unifi_" in low or "mcp_tool" in low:
        return ("🔌", detail or name, f"Kalder {detail or name}...")
    if any(k in low for k in ("subagent", "invoke_subagent", "swarm")):
        return ("🤖", "Subagent", "Kører subagent...")
    if any(k in low for k in ("update_steps", "todowrite", "todo", "plan")):
        return ("📋", "Opdaterer plan", "Opdaterer arbejdsgang...")
    return ("🔧", detail or name or "Værktøj", f"Kører {detail or name or 'værktøj'}...")


def _codex_name(item: dict[str, Any]) -> str:
    if item.get("type") == "mcp_tool_call":
        return f"mcp__{item.get('server') or ''}__{item.get('tool') or ''}"
    return str(item.get("type") or "")


def _codex_input(item: dict[str, Any]) -> Any:
    kind = item.get("type")
    if kind == "command_execution":
        # Codex pakker kommandoen ind i en skal, fx: bash -lc 'ls'
        cmd = str(item.get("command") or "")
        inner = re.match(r"^\S*(?:bash|sh|zsh) -l?c (['\"])(.*)\1$", cmd, re.S)
        return {"command": inner.group(2) if inner else cmd}
    if kind == "file_change":
        paths = [str(c.get("path")) for c in item.get("changes") or [] if isinstance(c, dict) and c.get("path")]
        return {"path": paths[0] if len(paths) == 1 else ", ".join(p.rsplit("/", 1)[-1] for p in paths) or item.get("path")}
    if kind == "mcp_tool_call":
        return item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
    return {"query": item.get("query")}


def _classify_phase(name: str, detail: str = "") -> tuple[str, str, str]:
    """Grupperer værktøjskald i overskuelige Antigravity-faser (Analyserer, Udfører rettelser, Tester, Færdiggør & pusher, Skriver svar)."""
    low = (name or "").lower()
    dlow = (detail or "").lower()
    comb = f"{low} {dlow}"
    if low in ("svar", "answer", "agent_response"):
        return ("answer", "✍️", "Skriver svar")
    if any(k in comb for k in ("update_steps", "todowrite", "todo", "plan")):
        return ("plan", "📋", "Planlægger opgaver")
    if any(k in comb for k in ("edit_file", "write_file", "file_change", "replace", "patch")) or low in ("edit", "write"):
        return ("edit", "✏️", "Udfører rettelser")
    if any(k in comb for k in ("bash", "run_command", "command_execution", "shell", "terminal")):
        if re.search(r"\b(git\s+(commit|push|tag|add)|gh\s+release|docker\s+(build|run|restart|compose|rm)|deploy|rollout)\b", dlow):
            return ("deploy", "🚀", "Færdiggør & pusher")
        if re.search(r"\b(pytest|npm\s+test|py_compile|node\s+--check|curl\b|vitest|jest|playwright|lint|check|verify)\b", dlow):
            return ("test", "🧪", "Tester & verificerer")
        if re.search(r"\b(ls\b|cat\b|head\b|tail\b|grep\b|rg\b|find\b|git\s+(status|diff|log)|ps\b|docker\s+inspect)\b", dlow):
            return ("analyze", "🔎", "Analyserer kode & kontekst")
        return ("exec", "⚙️", "Kører kommandoer")
    if any(k in comb for k in ("read_file", "file_read", "view_file", "grep", "glob", "search", "find", "webfetch")) or low == "read":
        return ("analyze", "🔎", "Analyserer kode & kontekst")
    if low.startswith("mcp") or "ha_" in comb or "unifi_" in comb or "mcp_tool" in comb:
        return ("mcp", "🔌", "Tjekker & styrer systemer")
    if any(k in comb for k in ("subagent", "invoke_subagent", "swarm")):
        return ("subagent", "🤖", "Koordinerer subagenter")
    return ("analyze", "🔎", "Analyserer opgave")


def _find_bin(name: str) -> str:
    cand = LOCAL_BIN / name
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return shutil.which(name) or name


_EFFORT_ORDER = ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"]


def provider_connected(pid: str) -> bool:
    if accounts.is_paused(pid):
        return False
    if pid == "ollama":
        return ollama_manager.connected()
    return accounts.logged_in(pid)


def _claude_env(account: str, env: dict[str, str]) -> dict[str, str]:
    accounts.environ(account, env)
    # Uden dette stopper Claude selv sine agenter i baggrunden 10 minutter efter svaret, når den ikke holdes åben.
    env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = str(12 * 3600 * 1000)
    return env


_CLAUDE_EFFORTS = ["low", "medium", "high", "xhigh", "max"]
_GROK_EFFORTS = ["low", "medium", "high", "xhigh"]
# Bruges kun, til Grok selv har oplyst sine modeller via `grok models`.
_GROK_KNOWN = (
    ("grok-4.6", "Grok 4.6", _GROK_EFFORTS),
    ("grok-4.5", "Grok 4.5", _GROK_EFFORTS),
    ("grok-4", "Grok 4", _GROK_EFFORTS),
    ("grok-code-fast-1", "Grok Code Fast", ["low", "medium", "high"]),
    ("grok-3-mini", "Grok 3 Mini", ["low", "medium", "high"]),
)


def _grok_entry(mid: str, name: str, efforts: list[str] | None = None) -> dict[str, Any]:
    eff = list(efforts) if efforts is not None else list(_GROK_EFFORTS)
    return {"id": mid, "label": name, "efforts": eff, "default_effort": "medium" if eff else ""}


def _ask_grok_models(account: str = "grok") -> list[dict[str, Any]]:
    """Henter den faktiske modelliste fra `grok models` for den valgte konto."""
    env = accounts.environ(account, os.environ.copy())
    try:
        proc = subprocess.run(
            [_find_bin("grok"), "models"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s or s.lower().startswith(("available models", "default model", "you are not")):
            continue
        s = s.lstrip("*-• ").strip()
        # Fx: "grok-4.6 (Grok 4.6)" eller "grok-4.6  Grok 4.6" eller blot "grok-4.6"
        m = re.match(r"^([A-Za-z0-9._:/-]+)(?:\s+\(([^)]+)\)|\s{2,}(.+))?$", s)
        if not m:
            continue
        mid = m.group(1).strip()
        if not mid or mid.lower() == "default" or mid in seen:
            continue
        seen.add(mid)
        raw_lbl = (m.group(2) or m.group(3) or "").strip()
        if not raw_lbl or raw_lbl.lower() == "default":
            raw_lbl = " ".join(w.upper() if w.lower() == "xai" else w.capitalize() for w in mid.replace("_", "-").split("-"))
        models.append(_grok_entry(mid, raw_lbl))
    return models
# Bruges kun, til Claude selv har oplyst sine modeller.
_CLAUDE_KNOWN = (
    ("claude-opus-5-6", "Opus 5.6", _CLAUDE_EFFORTS),
    ("claude-fable-5-2", "Fable 5.2", _CLAUDE_EFFORTS),
    ("claude-sonnet-5-6", "Sonnet 5.6", _CLAUDE_EFFORTS),
    ("claude-haiku-5-5", "Haiku 5.5", _CLAUDE_EFFORTS),
    ("claude-opus-5-5", "Opus 5.5", _CLAUDE_EFFORTS),
    ("claude-sonnet-5-5", "Sonnet 5.5", _CLAUDE_EFFORTS),
    ("claude-fable-5-1", "Fable 5.1", _CLAUDE_EFFORTS),
    ("claude-haiku-4-5", "Haiku 4.5", []),
    ("claude-sonnet-5", "Sonnet 5", _CLAUDE_EFFORTS),
    ("claude-opus-5", "Opus 5", _CLAUDE_EFFORTS),
    ("claude-fable-5", "Fable 5", _CLAUDE_EFFORTS),
    ("claude-opus-4-8", "Opus 4.8", _CLAUDE_EFFORTS),
    ("claude-opus-4-7", "Opus 4.7", _CLAUDE_EFFORTS),
    ("claude-opus-4-6", "Opus 4.6", ["low", "medium", "high", "max"]),
)


def _claude_entry(mid: str, name: str, efforts: list[str]) -> dict[str, Any]:
    return {
        "id": mid,
        "label": name if name.startswith("Claude") else f"Claude {name}",
        "efforts": list(efforts),
        "default_effort": "medium" if "medium" in efforts else (efforts[0] if efforts else ""),
    }


def _ask_claude_models(account: str) -> list[dict[str, Any]]:
    """Spørger Claude selv, hvilke modeller kontoen kan bruge. Der sendes ingen besked, så det koster ikke noget."""
    ask = {"type": "control_request", "request_id": "modeller", "request": {"subtype": "initialize"}}
    proc = subprocess.run(
        [
            _find_bin("claude"), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", "--safe-mode", "--setting-sources=", "--strict-mcp-config",
        ],
        input=json.dumps(ask) + "\n", capture_output=True, text=True, timeout=20,
        cwd=str(DATA_DIR), env=_claude_env(account, os.environ.copy()),
    )
    found: dict[str, dict[str, Any]] = {}
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") != "control_response":
            continue
        for m in ((ev.get("response") or {}).get("response") or {}).get("models") or []:
            mid = re.sub(r"-20\d{6}$", "", str(m.get("resolvedModel") or ""))
            if m.get("value") == "default" or not mid.startswith("claude-") or not m.get("displayName"):
                continue
            efforts = [str(e) for e in m.get("supportedEffortLevels") or []] if m.get("supportsEffort") else []
            found.setdefault(mid, _claude_entry(mid, str(m["displayName"]), efforts))
    return list(found.values())


def _discover_codex_models(home: Path) -> list[dict[str, Any]]:
    cache_file = home / "models_cache.json"
    cfg_file = home / "config.toml"
    configured_default: str | None = None
    if cfg_file.exists():
        try:
            m = re.search(r'^\s*model\s*=\s*"([^"]+)"', cfg_file.read_text(encoding="utf-8", errors="replace"), re.M)
            if m:
                configured_default = m.group(1)
        except Exception:
            pass

    items_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8", errors="replace"))
            for entry in data.get("models") or []:
                if not isinstance(entry, dict):
                    continue
                slug = str(entry.get("slug") or "").strip()
                if not slug or slug == "gpt-reserve" or slug.endswith("-auto-review"):
                    continue
                if entry.get("visibility") == "hide" and slug != configured_default:
                    continue
                effs = [
                    str(r.get("effort")).strip()
                    for r in (entry.get("supported_reasoning_levels") or [])
                    if isinstance(r, dict) and r.get("effort")
                ]
                if not effs:
                    effs = ["low", "medium", "high", "xhigh"]
                def_eff = "medium" if "medium" in effs else str(entry.get("default_reasoning_level") or effs[0])
                if slug not in items_by_id:
                    ordered_ids.append(slug)
                items_by_id[slug] = {
                    "id": slug,
                    "label": str(entry.get("display_name") or slug).strip(),
                    "about": str(entry.get("description") or "").strip(),
                    "efforts": effs,
                    "default_effort": def_eff,
                }
        except Exception:
            pass

    if configured_default and configured_default in items_by_id:
        ordered_ids = [configured_default] + [x for x in ordered_ids if x != configured_default]

    if ordered_ids:
        return [items_by_id[x] for x in ordered_ids]

    fallback = ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol"]
    if configured_default:
        fallback = [configured_default] + [m for m in fallback if m != configured_default]
    return [
        {
            "id": m,
            "label": m,
            "efforts": ["low", "medium", "high", "xhigh"],
            "default_effort": "medium",
        }
        for m in fallback
    ]


_AGY_ORCH_OPUS = "gemini-pro-orchestrator-opus"


def _with_agy_orchestrators(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tilføjer Orchestrator (Opus) når kontoen har både Orchestrator og Claude Opus, og placerer de vigtigste øverst."""
    items = list(models)
    has_orch = any("orchestrator" in str(m.get("id") or "").lower() for m in items)
    has_opus = any("claude-opus" in str(m.get("id") or "").lower() for m in items)
    if has_orch and has_opus and not any(m.get("id") == _AGY_ORCH_OPUS for m in items):
        entry = {"id": _AGY_ORCH_OPUS, "label": "Orchestrator (Opus)", "efforts": [], "default_effort": "", "variants": {}}
        at = next((i for i, m in enumerate(items) if "orchestrator" in str(m.get("id") or "").lower()), len(items))
        items.insert(at, entry)

    def rank(m: dict[str, Any]) -> int:
        mid = str(m.get("id") or "").lower()
        if mid == _AGY_ORCH_OPUS:
            return 3
        if "orchestrator-neon" in mid:
            return 4
        if "neon" in mid:
            return 0
        if "carbon" in mid:
            return 1
        if "helium" in mid:
            return 2
        if "claude-opus" in mid:
            return 5
        if "claude-sonnet" in mid:
            return 6
        if "orchestrator" in mid:
            return 7
        if "hydrogen" in mid:
            return 9
        return 8

    return sorted(items, key=rank)


def _group_agy_raw_models(raw_pairs: list[tuple[str, str]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for mid, label in raw_pairs:
        m = re.match(r"^(.+)-(low|medium|high|xhigh|max)$", mid, re.I)
        if m:
            base_id = m.group(1)
            eff = m.group(2).lower()
            clean_label = re.sub(r"\s*\((?:low|medium|high|xhigh|max)\)\s*$", "", label, flags=re.I).strip()
            entry = grouped.setdefault(
                base_id,
                {"id": base_id, "label": clean_label or base_id, "variants": {}},
            )
            entry["variants"][eff] = mid
        else:
            grouped.setdefault(
                mid,
                {"id": mid, "label": label or mid, "variants": {}},
            )

    result: list[dict[str, Any]] = []
    for entry in grouped.values():
        variants: dict[str, str] = entry["variants"]
        if variants:
            efforts = [e for e in _EFFORT_ORDER if e in variants] + [
                e for e in variants if e not in _EFFORT_ORDER
            ]
            def_eff = "medium" if "medium" in efforts else efforts[0]
        else:
            efforts = []
            def_eff = ""
        result.append(
            {
                "id": entry["id"],
                "label": entry["label"],
                "efforts": efforts,
                "default_effort": def_eff,
                "variants": variants,
            }
        )
    return _with_agy_orchestrators(result)


def _ask_agy_models(account: str = "agy") -> list[dict[str, Any]]:
    raw_pairs: list[tuple[str, str]] = []
    proc = subprocess.run([_find_bin("agy"), *accounts.args(account), "models"], capture_output=True, text=True, timeout=20, env=accounts.environ(account, os.environ.copy()))
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line or line.startswith("Fetching"):
                continue
            if "\t" in line:
                mid, label = line.split("\t", 1)
            else:
                parts = re.split(r"\s{2,}", line, maxsplit=1)
                if len(parts) != 2:
                    continue
                mid, label = parts
            raw_pairs.append((mid.strip(), label.strip()))
    return _group_agy_raw_models(raw_pairs)


def _known_agy_models() -> list[dict[str, Any]]:
    """Bruges kun, til Antigravity selv har oplyst sine modeller."""
    return _group_agy_raw_models([
        ("gemini-4-neon-low", "Gemini Neon (Low)"),
        ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
        ("gemini-4-neon-high", "Gemini Neon (High)"),
        ("gemini-4-neon-xhigh", "Gemini Neon (XHigh)"),
        ("gemini-4-carbon-low", "Gemini Carbon (Low)"),
        ("gemini-4-carbon-medium", "Gemini Carbon (Medium)"),
        ("gemini-4-carbon-high", "Gemini Carbon (High)"),
        ("gemini-helium-low", "Gemini Helium (Low)"),
        ("gemini-helium-medium", "Gemini Helium (Medium)"),
        ("gemini-helium-high", "Gemini Helium (High)"),
        ("gemini-helium-xhigh", "Gemini Helium (XHigh)"),
        ("gemini-4-hydrogen-low", "Gemini Hydrogen (Low)"),
        ("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)"),
        ("gemini-4-hydrogen-high", "Gemini Hydrogen (High)"),
        ("gemini-4-hydrogen-xhigh", "Gemini Hydrogen (XHigh)"),
        ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)"),
        ("gemini-pro-orchestrator", "Orchestrator (Carbon)"),
        ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
        ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
        ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
        ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)"),
        ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
        ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)"),
    ])


def _pick_closest_agy_effort(variants: dict[str, str], requested: str) -> str:
    req = (requested or "medium").lower().strip()
    if req in variants:
        return req
    if req in ("max", "ultra", "persistent", "xhigh"):
        order = ("xhigh", "high", "medium", "low")
    elif req == "high":
        order = ("high", "xhigh", "medium", "low")
    elif req in ("low", "none"):
        order = ("low", "medium", "high", "xhigh")
    else:
        order = ("medium", "high", "low", "xhigh")
    for cand in order:
        if cand in variants:
            return cand
    return next(iter(variants.keys()))


def _agy_orchestrator_settings(model_id: str | None, account: str = "agy") -> dict[str, Any] | None:
    """Session-indstillinger til Orchestrator (Opus): Claude Opus planlægger, Gemini Helium udfører."""
    if (model_id or "").strip() != _AGY_ORCH_OPUS:
        return None
    prov = _provider(account)
    models = prov.get("models") or []
    opus = next((m for m in models if "claude-opus" in str(m.get("id") or "").lower()), None)
    if not opus:
        return None
    ov = opus.get("variants") or {}
    planner = ov[_pick_closest_agy_effort(ov, "high")] if ov else opus["id"]
    exec_entry = next((m for m in models if "helium" in str(m.get("id") or "").lower()), None) or next(
        (m for m in models if "hydrogen" in str(m.get("id") or "").lower()), None
    )
    executor = ""
    if exec_entry:
        ev = exec_entry.get("variants") or {}
        executor = ev[_pick_closest_agy_effort(ev, "medium")] if ev else exec_entry["id"]
    return {"orchestrator": {"planner": planner, "executor": executor}}


def _resolve_agy_cli_target(model_id: str | None, effort: str | None, account: str = "agy") -> tuple[str, str, str, str | None]:
    """Omsætter (base_model, effort) eller legacy variant-ID til præcist agy --model uden --effort-konflikt."""
    catalog = get_model_catalog(force_refresh=False)
    agy_prov = next((p for p in catalog.get("providers", []) if p.get("id") == account), None)
    agy_models = {m["id"]: m for m in (agy_prov.get("models") if agy_prov else [])}

    raw_model = (model_id or "").strip() or (agy_prov.get("default_model") if agy_prov else "gemini-4-neon")
    raw_effort = (effort or "medium").strip().lower()

    if raw_model == _AGY_ORCH_OPUS:
        base_orch = "gemini-pro-orchestrator" if "gemini-pro-orchestrator" in agy_models else next(
            (mid for mid in agy_models if "orchestrator" in mid.lower() and mid != _AGY_ORCH_OPUS),
            "gemini-pro-orchestrator",
        )
        return _AGY_ORCH_OPUS, "", base_orch, None

    # 1. Direkte match på grupperet basis-model (fx "gemini-4-carbon" eller "gemini-pro-orchestrator-neon")
    if raw_model in agy_models:
        entry = agy_models[raw_model]
        variants = entry.get("variants") or {}
        if variants:
            chosen = _pick_closest_agy_effort(variants, raw_effort)
            return entry["id"], chosen, variants[chosen], None
        # Standalone model uden effort-varianter (fx Orchestrator) — understøtter ikke --effort
        return entry["id"], "", entry["id"], None

    # 2. Legacy fuldt variant-ID gemt på eksisterende chat (fx "gemini-4-carbon-high")
    m = re.match(r"^(.+)-(low|medium|high|xhigh|max)$", raw_model, re.I)
    if m:
        base_id, suffix_eff = m.group(1), m.group(2).lower()
        if base_id in agy_models:
            entry = agy_models[base_id]
            variants = entry.get("variants") or {}
            if variants:
                chosen = _pick_closest_agy_effort(variants, suffix_eff)
                return entry["id"], chosen, variants[chosen], None
        return base_id, suffix_eff, raw_model, None

    # 3. Ukendt model-ID
    if "orchestrator" in raw_model.lower():
        return raw_model, "", raw_model, None
    return raw_model, raw_effort, raw_model, (raw_effort or None)


_AGY_INVALID_MODEL_RE = re.compile(
    r"invalid model selection\b|is not recognized as a known model",
    re.I,
)


def _is_agy_invalid_model(text: str) -> bool:
    return bool(_AGY_INVALID_MODEL_RE.search(str(text or "")))


def _agy_model_priority(base_id: str) -> int:
    low = base_id.lower()
    if "orchestrator" in low:
        return 90
    for idx, key in enumerate(("neon", "carbon", "helium", "hydrogen", "claude-opus", "claude-sonnet")):
        if key in low:
            return idx
    return 50


def _pick_agy_fallback_model(
    err_text: str,
    requested_effort: str = "medium",
    failed_model: str = "",
    account: str = "agy",
) -> tuple[str, str, str, str] | None:
    """Finder bedste tilgængelige agy-model fra 'Available models:' i fejlbeskeden."""
    m = re.search(r"Available models:\s*\n(.+)", str(err_text or ""), re.I | re.S)
    if not m:
        return None
    raw_lines: list[str] = []
    for line in m.group(1).splitlines():
        s = line.strip()
        if not s:
            if raw_lines:
                break
            continue
        if line[:1].isspace() or s.startswith("- "):
            raw_lines.append(s.lstrip("- ").strip())
        elif raw_lines:
            break
    if not raw_lines:
        return None

    # Byg opslagstabel over display-navn -> (base_id, effort, cli_id, label) fra katalog + kendte modeller
    label_map: dict[str, tuple[str, str, str, str]] = {}
    catalog = get_model_catalog(force_refresh=False)
    agy_prov = next((p for p in catalog.get("providers", []) if p.get("id") == account), None)
    sources = list(agy_prov.get("models") or []) if agy_prov else []
    sources.extend(_known_agy_models())
    for entry in sources:
        base_id = str(entry.get("id") or "")
        base_label = str(entry.get("label") or base_id)
        variants = entry.get("variants") or {}
        if variants:
            for eff, cli_id in variants.items():
                disp = f"{base_label} ({'XHigh' if eff == 'xhigh' else eff.capitalize()})"
                label_map.setdefault(disp.lower(), (base_id, eff, cli_id, disp))
                label_map.setdefault(cli_id.lower(), (base_id, eff, cli_id, disp))
        elif base_id:
            label_map.setdefault(base_label.lower(), (base_id, "", base_id, base_label))
            label_map.setdefault(base_id.lower(), (base_id, "", base_id, base_label))

    failed_low = (failed_model or "").strip().lower()
    by_base: dict[str, dict[str, tuple[str, str]]] = {}
    standalone: list[tuple[str, str, str, str]] = []
    for item in raw_lines:
        hit = label_map.get(item.lower())
        if not hit:
            continue
        base_id, eff, cli_id, disp = hit
        if cli_id.lower() == failed_low:
            continue
        if eff:
            by_base.setdefault(base_id, {})[eff] = (cli_id, disp)
        else:
            standalone.append((base_id, "", cli_id, disp))

    if by_base:
        best_base = min(by_base.keys(), key=_agy_model_priority)
        eff_map = by_base[best_base]
        chosen_eff = _pick_closest_agy_effort({k: v[0] for k, v in eff_map.items()}, requested_effort)
        cli_id, disp = eff_map[chosen_eff]
        return best_base, chosen_eff, cli_id, disp
    if standalone:
        standalone.sort(key=lambda r: _agy_model_priority(r[0]))
        return standalone[0]
    return None


def _swap_cli_model_arg(cmd: list[str], new_model: str, drop_settings: bool = False) -> list[str]:
    """Udskifter --model-værdien i en CLI-kommando (og fjerner evt. --settings ved orchestrator-fallback)."""
    out: list[str] = []
    replaced = False
    i = 0
    while i < len(cmd):
        tok = cmd[i]
        if tok == "--model" and i + 1 < len(cmd):
            out.extend(["--model", new_model])
            replaced = True
            i += 2
            continue
        if drop_settings and tok == "--settings" and i + 1 < len(cmd):
            i += 2
            continue
        out.append(tok)
        i += 1
    if not replaced:
        out.extend(["--model", new_model])
    return out


def _found_models() -> dict[str, Any]:
    try:
        data = json.loads(_MODELS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _refresh_catalog() -> None:
    """Spørger værktøjerne selv, hvilke modeller de har. Tager nogle sekunder og kører derfor i en tråd."""
    global _MODELS_CACHE
    with _MODELS_LOCK:
        found = _found_models()
        jobs: dict[str, Any] = {a: partial(_ask_claude_models, a) for a in accounts.ids("claude") if provider_connected(a)}
        jobs |= {a: partial(_ask_agy_models, a) for a in accounts.ids("agy") if provider_connected(a)}
        jobs |= {a: partial(_ask_grok_models, a) for a in accounts.ids("grok") if provider_connected(a)}
        if provider_connected("ollama"):
            jobs["ollama"] = ollama_manager.refresh_models  # gemmer selv sin liste
        with ThreadPoolExecutor(max_workers=4) as pool:
            for key, job in [(k, pool.submit(j)) for k, j in jobs.items()]:
                try:
                    models = job.result()
                except Exception:
                    continue  # den gamle liste bruges, til det lykkes igen
                if models and key != "ollama":
                    found[key] = models
        try:
            tmp = _MODELS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
            tmp.replace(_MODELS_FILE)
        except OSError:
            pass
        _MODELS_CACHE = (time.time(), _build_catalog(found))


def rebuild_catalog() -> None:
    """Efter et skift i, hvad der er koblet på. Henter ikke noget nyt."""
    global _MODELS_CACHE
    _MODELS_CACHE = (_MODELS_CACHE[0] if _MODELS_CACHE else 0, _build_catalog(_found_models()))


def get_model_catalog(force_refresh: bool = False) -> dict[str, Any]:
    """Svarer straks med den sidst kendte liste og henter en ny i baggrunden, når den er blevet gammel."""
    global _MODELS_THREAD
    if force_refresh:
        _refresh_catalog()
    elif not _MODELS_CACHE:
        rebuild_catalog()
    running = _MODELS_THREAD is not None and _MODELS_THREAD.is_alive()
    if not running and time.time() - _MODELS_CACHE[0] > _MODELS_TTL:
        _MODELS_THREAD = threading.Thread(target=_refresh_catalog, daemon=True)
        _MODELS_THREAD.start()
        running = True
    return {**_MODELS_CACHE[1], "refreshing": running}


def _first(models: list[dict[str, Any]], part: str) -> str:
    """Den nyeste model i en familie. Listerne har de nyeste øverst."""
    return next((m["id"] for m in models if part in m["id"]), models[0]["id"] if models else "")


def _provider(pid: str) -> dict[str, Any]:
    return next((p for p in get_model_catalog()["providers"] if p["id"] == pid), {})


_AUTO_LEVELS: dict[str, tuple[str, list[tuple[str, tuple[str, ...], bool, bool]]]] = {
    # (family_root, foretrukne model-dele, kun_agent, kræv_match_uden_fallback)
    "small": (
        "low",
        [
            ("codex", ("",), False, False),
            ("agy", ("helium", "carbon"), False, False),
            ("claude-primary", ("haiku",), False, False),
            ("grok", ("mini", "fast", ""), False, False),
        ],
    ),
    "mid": (
        "medium",
        [
            ("claude-primary", ("sonnet",), False, False),
            ("agy", ("carbon",), False, False),
            ("agy", ("claude-sonnet",), True, True),
            ("codex", ("",), False, False),
            ("grok", ("",), False, False),
        ],
    ),
    # Stort trin: Gemini Neon først, så Claude Sonnet på høj indsats. Opus er sparet til "top".
    "big": (
        "high",
        [
            ("agy", ("orchestrator-neon", "neon"), False, False),
            ("claude-primary", ("sonnet",), False, False),
            ("codex", ("",), False, False),
            ("grok", ("",), False, False),
        ],
    ),
    # Øverste trin: kun når en opgave sidder fast på det store trin, eller når brugeren selv har sagt ja til Claudes store model.
    "top": (
        "high",
        [
            ("claude-primary", ("opus",), False, False),
            ("agy", ("orchestrator-opus", "claude-opus"), True, True),
        ],
    ),
}


def _agy_pool(model: str) -> str:
    """Antigravity har to kvote-puljer: Gemini og Claude/GPT. Orchestrator (Opus) bruger begge."""
    low = (model or "").lower()
    if "orchestrator" in low and ("opus" in low or "claude" in low):
        return "both"
    return "claude" if any(k in low for k in ("claude", "opus", "sonnet", "gpt")) else "gemini"


def _agy_gemini_fallback(
    account: str,
    model_id: str,
    effort: str,
    is_chat: bool = False,
) -> tuple[str, str, str, str | None, str] | None:
    """Finder bedste rene Gemini-model på samme Antigravity-konto, når Claude/GPT-puljen er brugt op."""
    if _agy_pool(model_id) not in ("claude", "both"):
        return None
    prov = _provider(account)
    models = prov.get("models") or _with_agy_orchestrators(_known_agy_models())
    gemini_ids = [
        str(m["id"])
        for m in models
        if _agy_pool(str(m.get("id") or "")) == "gemini"
        and not (is_chat and "orchestrator" in str(m.get("id") or "").lower())
    ]
    if not gemini_ids:
        return None
    low = (model_id or "").lower()
    if "orchestrator" in low and not is_chat:
        want_order = ("orchestrator-neon", "orchestrator", "neon", "carbon", "helium")
        want_eff = effort or "high"
    elif "opus" in low:
        want_order = ("neon", "carbon", "helium")
        want_eff = effort or "high"
    else:
        want_order = ("carbon", "neon", "helium")
        want_eff = effort or "medium"
    picked = next((mid for key in want_order for mid in gemini_ids if key in mid.lower()), gemini_ids[0])
    base, eff, cli_m, cli_e = _resolve_agy_cli_target(picked, want_eff, account)
    lbl = _short_name(account, base) or base
    return base, eff, cli_m, cli_e, lbl


def _busy_for() -> Callable[[dict[str, Any]], int]:
    """Antal opgaver der lige nu kører på den samme konto og kvote-pulje, så Smart spreder samtidige opgaver ud."""
    counts: dict[tuple[str, str], int] = {}
    for run in list(_ACTIVE_RUNS.values()):
        pid = str(run.get("provider") or "")
        if not pid:
            continue
        if accounts.is_agy(pid):
            pool = _agy_pool(str(run.get("model") or ""))
            for p in (("gemini", "claude") if pool == "both" else (pool,)):
                counts[(pid, p)] = counts.get((pid, p), 0) + 1
        else:
            counts[(pid, "")] = counts.get((pid, ""), 0) + 1

    def count(row: dict[str, Any]) -> int:
        pid = str(row.get("provider") or "")
        if not accounts.is_agy(pid):
            return counts.get((pid, ""), 0)
        pool = _agy_pool(str(row.get("model") or row.get("part") or ""))
        return max(counts.get((pid, "gemini"), 0), counts.get((pid, "claude"), 0)) if pool == "both" else counts.get((pid, pool), 0)

    return count


def _auto_rows(level: str | bool, fenced: bool = False, surface: str = "agent", exclude: set[str] | None = None) -> list[dict[str, Any]]:
    """Dem, Smart kan vælge imellem på et trin (small, mid, big): kun det, der er logget ind på. fenced: en gæst må kun bruge Claude og ChatGPT."""
    if isinstance(level, bool):
        level = "big" if level else "small"
    effort, specs = _AUTO_LEVELS.get(level, _AUTO_LEVELS["mid"])
    is_chat = surface == "chat"
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for first, parts, agent_only, strict in specs:
        if is_chat and agent_only:
            continue
        use_parts = tuple(p for p in parts if not (is_chat and "orchestrator" in p)) or parts
        for pid in accounts.ids(accounts.family(first)):
            if (exclude and pid in exclude) or (fenced and accounts.is_agy(pid)) or not provider_connected(pid):
                continue
            entry = _provider(pid)
            ids = [m["id"] for m in entry.get("models") or () if "fable" not in m["id"].lower() and not (is_chat and "orchestrator" in m["id"].lower())]
            chosen_part, model = "", None
            for part in use_parts:
                if part:
                    if hit := next((i for i in ids if part in i.lower()), None):
                        chosen_part, model = part, hit
                        break
                elif not strict:
                    chosen_part, model = part, smart.model(entry, "")
                    break
            if model is None and not strict:
                chosen_part = use_parts[-1]
                model = smart.model(entry, chosen_part)
            if model is None or (pid, model) in seen:
                continue
            seen.add((pid, model))
            row_effort = "" if "orchestrator" in model.lower() else (effort if accounts.is_agy(pid) else _fit_effort(pid, model, effort))
            rows.append({"provider": pid, "part": chosen_part, "model": model, "effort": row_effort})
    return rows


def _room(usage: dict[str, Any]) -> Callable[[dict[str, Any]], float]:
    """Hvor mange procent der er tilbage til en af _auto_rows. -1, når det ikke vides."""
    from app.usage_manager import most_used

    subs = {s["chat_provider"]: s for s in usage.get("subscriptions", []) if s.get("status") == "ok" and s.get("windows")}
    return lambda row: 100.0 - most_used(subs[row["provider"]], row.get("model") or row["part"]) if row["provider"] in subs else -1.0


def _short_name(pid: str, model: str) -> str:
    return smart.name(model, next((str(m.get("label") or "") for m in _provider(pid).get("models") or [] if m["id"] == model), ""))


def _fit_effort(pid: str, model: str, effort: str) -> str:
    """Grundighed, som modellen kan bruge. Tom, hvis den ikke har sådan et valg."""
    prov = _provider(pid)
    entry = next((m for m in prov.get("models") or [] if m["id"] == model), None)
    if not entry:
        return effort
    allowed = entry.get("efforts", prov.get("efforts") or [])  # "Auto" har ikke noget valg på de enkelte modeller
    if not allowed or effort in allowed:
        return effort if allowed else ""
    if effort not in _EFFORT_ORDER:
        return entry.get("default_effort") or allowed[0]
    at = _EFFORT_ORDER.index(effort)
    return min(allowed, key=lambda e: abs(_EFFORT_ORDER.index(e) - at) if e in _EFFORT_ORDER else 99)


def fit_ultracode(pid: str, model: str, surface: str, ultracode: Any) -> str:
    """Hvor mange agenter Ultracode må bruge her, eller tom. Findes kun hos Claude, på de modeller der kan, og ikke i Chat."""
    prov = _provider(pid)
    model = model or prov.get("default_model") or ""  # samtaler hentet fra Claude-appen har ikke altid en model
    can = surface != "chat" and any(m["id"] == model and m.get("ultracode") for m in prov.get("models") or [])
    return claude_live.size_of(ultracode) if can else ""


def _account_entry(acc: dict[str, Any], found: dict[str, Any]) -> dict[str, Any]:
    """En konto på listen over dem, der kan svare. Kender hubben ikke dens egne modeller endnu, vises den førstes."""
    pid, fam = acc["id"], acc["family"]
    first = accounts.ids(fam)[0]
    if fam == "claude":
        models = found.get(pid) or found.get(first) or [_claude_entry(*m) for m in _CLAUDE_KNOWN]
        default, name, efforts = _first(models, "sonnet"), "Claude", ["low", "medium", "high", "max"]
    elif fam == "codex":
        own = accounts.home(pid)
        models = _discover_codex_models(own if (own / "models_cache.json").exists() else accounts.home(first))
        default, name, efforts = models[0]["id"] if models else "gpt-6.3-astra", "Codex / GPT", ["low", "medium", "high", "xhigh"]
    elif fam == "grok":
        models = found.get(pid) or found.get(first) or [_grok_entry(*m) for m in _GROK_KNOWN]
        default, name, efforts = models[0]["id"] if models else "grok-4.6", "Grok (xAI)", list(_GROK_EFFORTS)
    else:
        models = _with_agy_orchestrators(found.get(pid) or found.get(first) or _known_agy_models())
        default, name, efforts = _first(models, "neon") or (models[0]["id"] if models else "gemini-4-neon"), "Antigravity (agy)", ["low", "medium", "high", "xhigh"]
    return {
        "id": pid, "name": account_names.full(name, pid), "vendor": accounts.FAMILIES[fam]["vendor"], "color": accounts.color(pid), "family": fam, "family_name": accounts.FAMILIES[fam]["name"],
        "chat_name": account_names.full(accounts.FAMILIES[fam]["name"], pid), "default_model": default, "efforts": efforts, "default_effort": "medium", "models": models,
        "number": accounts.number(pid), "paused": bool(acc.get("paused")), "hidden": not accounts.active(acc),  # de skjulte og pausede er kun med, så gamle samtaler har et navn
    }


def _build_catalog(found: dict[str, Any]) -> dict[str, Any]:
    catalog = {
        "providers": [
            {
                "id": "auto",
                "name": "⚡ Auto-Router (Smart)",
                "vendor": "Auto",
                "color": "#f59e0b",
                "default_model": "smart",
                "efforts": ["low", "medium", "high"],
                "default_effort": "medium",
                "models": [
                    {"id": "smart", "label": "Smart (vælg bedste & mest ledige kvote)"},
                    {"id": "fast", "label": "Hurtigst (laveste token-forbrug)"},
                    {"id": "best", "label": "Stærkest (arkitektur & dyb fejlfinding)"},
                ],
            },
        ]
    }
    catalog["providers"] += [_account_entry(a, found) for a in accounts.everyone()]
    for prov in catalog["providers"]:
        if prov["id"].startswith("claude"):  # Ultracode (Claude sætter selv flere agenter i gang) slås til oven på indsatsen
            for entry in prov["models"]:
                entry["ultracode"] = "xhigh" in (entry.get("efforts") or [])
        prov["connected"] = prov["id"] == "auto" or provider_connected(prov["id"])
        prov.setdefault("chat_name", prov["name"])
        # Antigravity har også agent-modeller og Claude. De hører ikke til i Gemini-chatten.
        prov["chat_models"] = [m["id"] for m in prov["models"] if not accounts.is_agy(prov["id"]) or (m["id"].startswith("gemini") and "orchestrator" not in m["id"])]
    local = ollama_manager.catalog_entry()
    if local:
        catalog["providers"].append({**local, "connected": True})
    return catalog


def _chat_path(chat_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{6,24}", chat_id):
        raise ValueError("Ugyldigt chat-ID")
    return CHATS_DIR / f"{chat_id}.json"


def _save_chat(chat: dict[str, Any]) -> None:
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    p = _chat_path(chat["id"])
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(chat, ensure_ascii=False))  # uden indryk: under den halve tid og mindre. raad.py leder efter »"part_of": "«, så behold mellemrummene
            f.flush()
            os.fsync(f.fileno())  # ellers kan samtalen være tom efter et strømsvigt
        tmp.replace(p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    with _LIST_LOCK:
        _LIST["rev"] += 1


def load_chat(chat_id: str) -> dict[str, Any] | None:
    p = _chat_path(chat_id)
    if not p.exists():
        return None
    chat = json.loads(p.read_text(encoding="utf-8"))
    if chat.get("effort") == "ultracode":  # før 4.20 var Ultracode et trin på indsatsen
        chat.update(effort="xhigh", ultracode=True)
    return chat


class _ChatLock:
    """Gælder både mellem tråde og mellem to udgaver af hubben, der kører samtidig under en opdatering. Må tages igen af den, der har den."""

    def __init__(self) -> None:
        self._threads = threading.RLock()
        self._depth = 0
        self._fd = -1

    def __enter__(self) -> None:
        self._threads.acquire()
        try:
            if not self._depth:
                self._fd = self._shared()
            self._depth += 1
        except BaseException:
            self._threads.release()
            raise

    def __exit__(self, *_exc: object) -> None:
        self._depth -= 1
        try:
            if not self._depth and self._fd >= 0:
                fd, self._fd = self._fd, -1
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)  # et program, der startes lige nu, kan have en kopi af filen åben
                finally:
                    os.close(fd)
        finally:
            self._threads.release()

    @staticmethod
    def _shared() -> int:
        try:
            CHATS_DIR.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(CHATS_DIR.with_name("chats.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return -1  # kan der ikke skrives i datamappen, skal samtalerne stadig kunne læses
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except BaseException:
            os.close(fd)
            raise
        return fd


# Holdes kun, mens en samtale læses, ændres og gemmes, så to ændringer på samme tid ikke fortryder hinanden.
CHAT_LOCK = _ChatLock()


def save_changes(chat_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
    """Gemmer kun de nævnte felter. Alt det, brugeren har ændret i mellemtiden (navn, projekt, model), bliver stående."""
    with CHAT_LOCK:
        chat = load_chat(chat_id)
        if chat is None:
            return None  # slettet imens, og så skal den ikke komme igen
        chat.update(changes)
        _save_chat(chat)
        return chat


# --- Kladden til det svar, der er i gang. Går hubben ned, ligger det, der nåede at komme, her. ---

def _draft_path(chat_id: str) -> Path:
    return _chat_path(chat_id).with_suffix(".kladde")


def _write_draft(chat_id: str, asked: str, message: dict[str, Any], how: dict[str, Any] | None = None) -> int:
    return _put_draft(chat_id, json.dumps({"asked": asked, "message": message, "how": how}))


def _put_draft(chat_id: str, data: str) -> int:
    p = _draft_path(chat_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".ny")
    tmp.write_text(data, encoding="utf-8")
    tmp.replace(p)
    return len(data)


def _save_draft(chat_id: str, carry_on: bool = False) -> None:
    """Lægger et svar, der aldrig blev færdigt, ind i samtalen. carry_on: agenten skal selv fortsætte, hvor den slap (resume.py)."""
    path = _draft_path(chat_id)
    with CHAT_LOCK:
        if not path.exists() or is_running(chat_id):
            return
        try:
            draft = json.loads(path.read_text(encoding="utf-8"))
            msg, asked = draft["message"], draft["asked"]
        except (ValueError, KeyError, TypeError):
            path.unlink()
            return
        chat = load_chat(chat_id)
        have = {m.get("id") for m in (chat or {}).get("messages", [])}
        if chat and asked in have and msg["id"] not in have:
            msg.update(parts=flow.stopped(msg["parts"], CUT_OFF), content=f"{msg['content']}\n\n{CUT_OFF}".strip(), interrupted=True, created_at=int(time.time()))
            branch.place(chat["messages"], msg)
            changes = {"messages": chat["messages"], "updated_at": msg["created_at"]}
            question = next(m for m in chat["messages"] if m.get("id") == asked)
            if not msg.get("aside") and str(question.get("content") or "").split()[:1] != ["/compact"]:  # en halv nedkortning ændrer ikke, hvem der kender samtalen
                changes.update(last_provider=msg["provider"], last_surface=msg["surface"])
            from app import resume
            again = resume.plan(draft.get("how"), "restart", msg["id"], resume.last_seen(path)) if carry_on else None
            if again:
                changes["resume"] = again
            if chat.get("app"):
                changes["app_offset"] = claude_live.file_end({**chat, **changes}) or None
            save_changes(chat_id, changes)
            if chat.get("side"):
                pass  # den, der bad om hjælpen, er også væk
            elif chat.get("part_of"):
                _append_message(chat["part_of"], {**msg, "agent_role": chat["title"], "sid": ""})
            elif not again and not chat.get("sync_hidden"):
                push.mark(chat_id, failed=True)
        path.unlink()
        if chat and chat.get("part_of"):
            delete_chat(chat_id)


def save_interrupted() -> None:
    """Når en udgave tager over: svar, som ingen er i gang med længere."""
    for path in CHATS_DIR.glob("*.kladde"):
        try:
            _save_draft(path.stem, carry_on=True)
        except (OSError, ValueError, KeyError) as exc:
            print(f"[AI-CLI-Hub] Et afbrudt svar kunne ikke gemmes: {exc!r}", flush=True)
    from app import resume
    resume.collect()


# Listen hentes hvert halvandet sekund af hver side og af køen, så uændrede filer læses ikke igen.
_LIST_LOCK = threading.RLock()
_LIST_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_LIST: dict[str, Any] = {"rev": 0, "seen": -1, "at": 0.0, "rows": []}


def _started(chat: dict[str, Any]) -> int:
    """Hvornår samtalen begyndte. En samtale, der er hentet ind, er ældre end sin egen fil."""
    made = chat.get("created_at") or 0
    first = next((m.get("created_at") for m in chat.get("messages") or [] if m.get("created_at")), 0)
    if chat.get("branch_of") or not first:  # en gren har de gamle beskeder med
        return int(made or chat.get("updated_at") or 0)
    return int(min(made or first, first))


def _preview(chat: dict[str, Any]) -> str:
    """Den seneste linje i samtalen, til listen."""
    for m in reversed(chat.get("messages") or []):
        text = " ".join(re.sub(r"```.*?```|[*#`>|]", " ", str(m.get("content") or "")[:2000], flags=re.S).split())
        text = text or (plain_text.named(m.get("attachments")) if m.get("role") == "user" else spoerg.in_text(str(m.get("content") or "")))
        if text:
            return ("Dig: " if m.get("role") == "user" else "") + text[:110]
    return ""


def _asked(chat: dict[str, Any]) -> str:
    """Det sidste, brugeren har bedt om. Vises ved dem, der arbejder på det."""
    for m in reversed(chat.get("messages") or []):
        if m.get("role") == "user" and (text := " ".join(plain_text.clean(str(m.get("content") or "")[:4000]).split())):
            return text[:240]
    return ""


def _question(chat: dict[str, Any]) -> str:
    """Det spørgsmål, agenten sluttede med, og som brugeren ikke har svaret på endnu."""
    last = next(iter((chat.get("messages") or [])[-1:]), {})
    if last.get("role") != "assistant":
        return ""
    if asked := spoerg.in_text(str(last.get("content") or "")):
        return asked
    text = re.sub(r"[*_`]", "", str(last.get("content") or "")[-600:]).strip()
    if not text.endswith("?"):
        return ""
    return re.split(r"(?<=[.!?:])\s+", text.splitlines()[-1].lstrip("-> #"))[-1][:160]


def run_doing(run: dict[str, Any]) -> str:
    """Det, der sker lige nu i et svar."""
    for part in reversed(run.get("parts") or []):
        for step in reversed(part.get("steps") or []):
            if not step.get("done"):
                return step.get("now") or flow.words(step)
    return str(run.get("status") or "")


def run_line(run: dict[str, Any]) -> dict[str, Any]:
    """Det samme til en kort linje: enten trinnet eller nogle få ord."""
    step = next((s for p in reversed(run.get("parts") or []) for s in reversed(p.get("steps") or []) if not s.get("done")), None)
    if step and step["kind"] == "agent":  # hjælperen har sin egen linje
        return {"say": "Venter på sin hjælper"}
    if step:
        return {"step": {k: step.get(k) for k in ("kind", "label", "now")}}
    said = str(run.get("status") or "").rstrip(".… ")
    return {"say": "Skriver" if said.startswith("Skriver") else "Tænker" if not said or said.startswith("Analyserer") else said}


def list_row(key: str, by_session: bool = False) -> dict[str, Any]:
    """Det, listen husker om en samtale, også de skjulte og arkiverede. {} når den ikke kendes."""
    with _LIST_LOCK:
        if by_session:
            return next((r for _, _, r in list(_LIST_CACHE.values()) if key in r["sids"]), {})
        hit = _LIST_CACHE.get(f"{key}.json")
        return hit[2] if hit else {}


def _next_up(chat: dict[str, Any]) -> dict[str, Any] | None:
    first = next(iter(chat.get("queue") or []), None)
    return first and {"text": " ".join(str(first.get("prompt") or "").split())[:120], "error": bool(first.get("error")), "hold": bool(first.get("hold"))}


def is_archived(chat: dict[str, Any]) -> int:
    """Hvornår samtalen blev arkiveret. 0, når der er skrevet i den siden."""
    at = chat.get("archived") or 0
    if at and any(m.get("role") == "user" and (m.get("created_at") or 0) > at for m in chat.get("messages") or []):
        return 0
    return at


def _queue_held_meta(chat: dict[str, Any]) -> dict[str, Any] | None:
    held = next((q for q in chat.get("queue") or [] if q.get("hold") or q.get("error")), None)
    if not held:
        return None
    return {
        "id": str(held.get("id") or ""),
        "created_at": int(held.get("created_at") or 0),
        "error": str(held.get("error") or ""),
        "hold": held.get("hold") if isinstance(held.get("hold"), dict) else None,
        "provider": str(held.get("provider") or ""),
    }


def how_it_stands(chat: dict[str, Any]) -> dict[str, Any]:
    """Det, opsynet skal vide om køen og det seneste svar, uden at læse hele samtalen igen (watch.py)."""
    seen = branch.visible(chat)
    last = seen[-1] if seen else {}
    answer = last.get("role") == "assistant"
    failed = answer and bool(last.get("failed"))
    steps = [s for p in last.get("parts") or [] for s in p.get("steps") or []] if answer else []
    return {
        "queue_held": _queue_held_meta(chat),
        "last_asks": bool(steps) and steps[-1].get("kind") == "ask" and not steps[-1].get("qa"),  # et spørgsmål uden svar (Puls)
        "last_failed": failed,
        "last_interrupted": answer and bool(last.get("interrupted")),
        "last_at": int(last.get("created_at") or 0),
        "last_provider": str(last.get("provider") or chat.get("last_provider") or chat.get("provider") or ""),
        "last_content": push.first_line(str(last.get("content") or "").replace("⚠️", ""), 160) if failed else "",
        "last_user_id": next((str(m.get("id") or "") for m in reversed(seen) if m.get("role") == "user" and m.get("id")), ""),
    }


def _list_rows() -> list[dict[str, Any]]:
    """Det, der står i samtalernes filer. Der ses kun efter igen, når hubben har gemt noget, eller der er gået et sekund."""
    now = time.monotonic()
    with _LIST_LOCK:
        rev = _LIST["rev"]
        if _LIST["seen"] == rev and now - _LIST["at"] < 1:
            return list(_LIST["rows"])
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    files = list(CHATS_DIR.glob("*.json"))
    file_names = {f.name for f in files}
    with _LIST_LOCK:
        for name in set(_LIST_CACHE) - file_names:
            _LIST_CACHE.pop(name, None)
    rows: list[dict[str, Any]] = []
    for f in files:
        try:
            st = f.stat()
            with _LIST_LOCK:
                hit = _LIST_CACHE.get(f.name)
            if not hit or hit[0] != st.st_mtime_ns or hit[1] != st.st_size:
                c = json.loads(f.read_text(encoding="utf-8"))
                entry = {
                    "id": c["id"],
                    "title": c.get("title", "Ny opgave"),
                    "cwd": c.get("cwd", str(HOME / "projects")),
                    "provider": c.get("provider", "claude-primary"),
                    "by": answered_by(c),
                    "model": c.get("model", ""),
                    "effort": "xhigh" if c.get("effort") == "ultracode" else c.get("effort", "medium"),
                    "mode": c.get("mode", "auto"),
                    "surface": c.get("surface", "agent"),
                    "project_id": c.get("project_id", ""),
                    "pinned": bool(c.get("pinned")),
                    "message_count": len(c.get("messages", [])),
                    "updated_at": c.get("updated_at", c.get("created_at", 0)),
                    "created_at": _started(c),
                    "sync_hidden": bool(c.get("sync_hidden")),
                    "deleted": bool(c.get("deleted")),
                    "archived": is_archived(c),
                    "app_url": (c.get("app") or {}).get("url", ""),
                    "app_mine": bool((c.get("app") or {}).get("mine")) and not c.get("guest"),
                    "queued": len(c.get("queue") or []),
                    "held": [q["hold"]["for"] for q in c.get("queue") or [] if q.get("hold")],
                    "resume": bool(c.get("resume")),
                    "behind": bool(c.get("behind")),
                    "budget_paused": bool(c.get("budget_paused")),
                    "next": _next_up(c),
                    "provider_sessions": dict(c.get("provider_sessions") or {}),
                    "chat_sessions": dict(c.get("chat_sessions") or {}),
                    "imported_uid": str(c.get("imported_uid") or ""),
                    "imported_web": bool(c.get("imported_web")),
                    "imported_source": str(c.get("imported_source") or ""),
                    "imported_label": str(c.get("imported_label") or ""),
                    "imported_color": str(c.get("imported_color") or ""),
                    "external_url": str(c.get("external_url") or ""),
                    "sids": list(dict.fromkeys(s for s in [*(c.get("provider_sessions") or {}).values(), str(c.get("imported_uid") or "").rsplit(":", 1)[-1]] if s)),
                    "part_of": bool(c.get("part_of") or c.get("panel_of")),  # en agent på et hold
                    "preview": _preview(c),
                    "question": _question(c),
                    "asked": _asked(c),
                    **how_it_stands(c),
                }
                hit = (st.st_mtime_ns, st.st_size, entry)
                with _LIST_LOCK:
                    _LIST_CACHE[f.name] = hit
        except Exception:
            continue
        if not hit[2]["sync_hidden"]:
            rows.append(hit[2])
    with _LIST_LOCK:
        _LIST.update(seen=rev, at=now, rows=rows)
        return list(rows)


def list_chats(archived: bool = False) -> list[dict[str, Any]]:
    """Samtalerne på listerne. De slettede er aldrig med, og de arkiverede kun, når der bedes om dem."""
    items: list[dict[str, Any]] = []
    elsewhere = claude_live.working_elsewhere()
    behind = {**handover.behind_elsewhere(), **{cid: len(tasks) for cid, tasks in claude_live.background().items()}}
    _drop_keys = ("sids", "deleted", "archived", "next", "asked", "provider_sessions", "chat_sessions", "imported_uid")
    for row in _list_rows():
        if row["deleted"] or (row["archived"] and not archived):
            continue
        item = {k: v for k, v in row.items() if k not in _drop_keys}
        run = _ACTIVE_RUNS.get(item["id"])
        there = next((s for s in row["sids"] if s in elsewhere), None)
        item["running"] = is_running(item["id"]) or bool(there)
        # Et program, hubben ikke selv har startet, og derfor ikke kan stoppe. Den udgave, der kørte før en opdatering, er også hubben.
        item["outside"] = bool(there) and "sessionId" in elsewhere[there] and not is_running(item["id"]) \
            and item["id"] not in handover.runs_elsewhere() and item["id"] not in handover.behind()
        # Svaret er færdigt, men noget, det satte i gang, arbejder videre
        item["behind"] = 0 if item["running"] else behind.get(item["id"], 0)
        item["ask"] = spoerg.waiting(item["id"]) or handover.runs_elsewhere().get(item["id"], {}).get("ask")
        item["doing"] = spoerg.WAIT if item["ask"] else run_doing(run) if run else ""
        items.append(item)
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items


def create_chat(
    title: str | None = None,
    cwd: str | None = None,
    provider: str = "claude-primary",
    model: str | None = None,
    effort: str = "medium",
    mode: str = "auto",
    project_id: str = "",
    surface: str = "agent",
    ultracode: Any = False,
) -> dict[str, Any]:
    now = int(time.time())
    cid = secrets.token_hex(6)
    target_cwd = cwd if (cwd and Path(cwd).is_dir()) else str(HOME / "projects")
    many = claude_live.size_of(ultracode or effort == "ultracode")
    chat = {
        "id": cid,
        "title": (title or "").strip() or "Ny opgave",
        "cwd": target_cwd,
        "provider": provider,
        "model": model or "",
        "effort": "xhigh" if effort == "ultracode" else effort or "medium",
        "ultracode": many or False,  # ellers hvor mange agenter
        **({"ultracode_at": now} if many else {}),  # valgt her, så appen ikke slår det fra
        "mode": mode or "auto",
        "surface": "chat" if surface == "chat" else "agent",
        "project_id": project_id or "",
        "created_at": now,
        "updated_at": now,
        "last_provider": None,
        "provider_sessions": {},
        "messages": [],
    }
    _save_chat(chat)
    return chat


def update_chat_settings(
    chat_id: str,
    title: str | None = None,
    cwd: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    mode: str | None = None,
    project_id: str | None = None,
    surface: str | None = None,
    pinned: bool | None = None,
    ultracode: Any = None,
) -> dict[str, Any]:
    if effort == "ultracode":  # en side, der blev åbnet før 4.20
        effort, ultracode = "xhigh", True
    with CHAT_LOCK:
        chat = load_chat(chat_id)
        if not chat:
            raise ValueError("Chat findes ikke")
        if pinned is not None:
            chat["pinned"] = pinned
        if title is not None and title.strip():
            chat["title"] = title.strip()
            chat["custom_title"] = True
        if cwd is not None and Path(cwd).is_dir():
            chat["cwd"] = cwd
        if provider is not None:
            chat["provider"] = provider
        if model is not None:
            chat["model"] = model
            chat["model_picked_at"] = int(time.time())
        if effort is not None:
            chat["effort"] = effort
        if ultracode is not None:
            chat["ultracode"] = claude_live.size_of(ultracode) or False
            chat["ultracode_at"] = int(time.time())
        if mode is not None and mode in ("auto", "accept-edits", "plan", "manual"):
            chat.update(spoerg.before_plan(chat.get("mode", "auto"), mode))
            chat["mode"] = mode
        if surface in ("agent", "chat"):
            chat["surface"] = surface
        if project_id is not None:
            if project_id != (chat.get("project_id") or ""):
                chat["project_manual"] = True
            chat["project_id"] = project_id
        # At fastgøre en samtale gør den ikke nyere
        if any(v is not None for v in (title, cwd, provider, model, effort, mode, project_id, surface, ultracode)):
            chat["updated_at"] = int(time.time())
        _save_chat(chat)
        return chat


def choice_of(chat: dict[str, Any]) -> tuple[str, str, str]:
    """Samtalens model, indsats og Ultracode, sådan som de kan bruges sammen."""
    provider, model = str(chat.get("provider") or ""), str(chat.get("model") or "")
    return model, _fit_effort(provider, model, str(chat.get("effort") or "")), fit_ultracode(provider, model, str(chat.get("surface") or ""), chat.get("ultracode"))


def answered_by(chat: dict[str, Any]) -> str:
    """Den, der svarer i samtalen. Står den på Auto, er det den, der svarede sidst."""
    chosen = chat.get("provider", "claude-primary")
    return (chat.get("last_provider") if chosen == "auto" else "") or chosen


def list_open_in_app() -> list[dict[str, Any]]:
    """Samtaler startet i hubben, som også står i Claude-appen."""
    return [c for c in list_chats(archived=True) if c["app_mine"] and accounts.is_claude(c["by"]) and not accounts.gone(c["by"]) and not accounts.is_paused(c["by"])]


def delete_chat(chat_id: str, still: Callable[[dict[str, Any]], bool] | None = None) -> bool:
    """Fjerner samtalen helt. still: prøves på samtalen, som den er nu, så en, der er hentet frem imens, bliver."""
    from app import sources
    from app.history_manager import _chat_owned_uids

    p = _chat_path(chat_id)
    with CHAT_LOCK:
        if not p.exists():
            return False
        try:
            chat = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            chat = {}
        if still and not still(chat):
            return False
        # Under samme lås, så synkroniseringen ikke kan nå at hente den ind igen.
        sources.hide("uids", list(_chat_owned_uids(chat)))
        p.unlink()
        _draft_path(chat_id).unlink(missing_ok=True)
        with _LIST_LOCK:
            _LIST["rev"] += 1
    try:
        file_changes.forget(chat, CHATS_DIR.glob("*.json"))
    except Exception:
        pass
    shutil.rmtree(UPLOADS_DIR / chat_id, ignore_errors=True)  # også for de skjulte samtaler, som hold og hjælpere bruger
    return True


def export_chat_markdown(chat_id: str) -> tuple[str, str]:
    """Samtalen som en fil, der kan læses: spørgsmål, svar og navnene på de vedhæftede filer."""
    chat = load_chat(chat_id)
    if not chat:
        raise ValueError("Chat findes ikke")
    title = chat.get("title") or "Samtale"
    safe = re.sub(r"[^a-zA-Z0-9æøåÆØÅ._-]+", "-", title).strip("-.")[:60] or "samtale"
    names = {"claude": "Claude", "codex": "ChatGPT", "agy": "Gemini", "ollama": "Ollama"}
    lines, before = [f"# {title}", ""], ""

    def add(who: str, m: dict[str, Any], text: str) -> None:
        lines.extend([f"## {who}", ""])
        if files := [str(a.get("name") or a.get("saved_name") or "fil") for a in m.get("attachments") or []]:
            lines.extend([f"Vedhæftet: {', '.join(files)}", ""])
        if text := text.strip():
            lines.extend([text, ""])

    for m in branch.visible(chat):
        day = time.strftime("%d.%m.%Y", time.localtime(m["created_at"])) if m.get("created_at") else ""
        if day and day != before:
            lines += [f"*{day}*", ""]
            before = day
        provider = str(m.get("provider") or "")
        who = "Dig" if m.get("role") == "user" else names.get(accounts.family(provider)) or accounts.FAMILIES.get(accounts.family(provider), {}).get("name", "Svar")
        parts = m.get("parts") or []
        if not any(p.get("t") == "said" for p in parts):
            add(who, m, str(m.get("content") or ""))
            continue
        said: list[str] = []  # det, brugeren skrev undervejs, står kun i delene
        for p in [*parts, {"t": "said"}]:
            if p.get("t") != "said":
                said.append(str(p.get("text") or "").strip())
                continue
            if any(said):
                add(who, {}, "\n\n".join(t for t in said if t))
            said = []
            if p.get("content") or p.get("attachments"):
                add("Dig", p, str(p.get("content") or ""))
    return f"{safe}.md", "\n".join(lines)


def _control_hint(chat: dict[str, Any]) -> str:
    from app import styring

    try:
        styring.chat_for(chat["id"])
    except styring.Refused:
        return ""
    return media.control_hint(**styring.connected())


def _halt(proc: Any) -> None:
    """Claude, der holdes åben, afbrydes kun i sit svar. De andre stoppes helt med det, de selv har sat i gang."""
    if isinstance(proc, claude_live.Turn):
        proc.terminate()
    else:
        programs.stop(proc)


def cancel_chat(chat_id: str) -> bool:
    stopped = False
    proc = _RUNNING_PROCS.get(chat_id)
    if proc and proc.returncode is None:
        _halt(proc)
        stopped = True
    task = _RUN_TASKS.get(chat_id)
    if task and not task.done():
        task.cancel()
        stopped = True
    if not _ACTIVE_RUNS.get(chat_id, {}).get("closing"):
        from app import resume
        resume.drop(chat_id)  # brugeren vil ikke have, at det fortsætter
    return stopped


async def cancel_and_wait(chat_id: str) -> bool:
    """Stopper svaret og venter, til det halve svar er gemt, så siden kan hente det med det samme."""
    task = _RUN_TASKS.get(chat_id)
    stopped = cancel_chat(chat_id)
    if task and not task.done():
        await asyncio.wait({task}, timeout=5)
    if spoerg.waiting(chat_id):  # Claude spørger om noget efter svaret
        await claude_live.stop_current(chat_id)
        stopped = True
    return stopped


IMAGE_EXT_RE = re.compile(r"\.(png|jpe?g|webp|gif|bmp|svg)$", re.I)


def save_upload(chat_id: str, filename: str, content: bytes) -> dict[str, Any]:
    chat = load_chat(chat_id)
    if not chat or chat.get("deleted"):
        raise ValueError("Samtalen er slettet")
    safe_name = re.sub(r"\.{2,}", ".", re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename).name))[:80] or "upload.bin"
    dest_dir = UPLOADS_DIR / chat_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved_name = f"{int(time.time())}_{secrets.token_hex(3)}_{safe_name}"
    dest = dest_dir / saved_name
    dest.write_bytes(content)
    if not load_chat(chat_id):  # slettet helt, mens filen blev skrevet
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise ValueError("Samtalen er slettet")
    is_image = bool(IMAGE_EXT_RE.search(safe_name))
    return {
        "name": safe_name,
        "saved_name": saved_name,
        "path": str(dest),
        "url": f"/api/chats/{chat_id}/files/{saved_name}",
        "is_image": is_image,
        "size": len(content),
    }


def get_upload_path(chat_id: str, saved_name: str) -> Path:
    _chat_path(chat_id)  # validér chat_id
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,120}", saved_name) or ".." in saved_name:
        raise ValueError("Ugyldigt filnavn")
    target = (UPLOADS_DIR / chat_id / saved_name).resolve()
    base = (UPLOADS_DIR / chat_id).resolve()
    if base not in target.parents or not target.is_file():
        raise FileNotFoundError("Fil findes ikke")
    return target


def _messages_since_compact(chat: dict[str, Any], msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Beskeder efter seneste /clear eller /compact (uden tomme /compact-forsøg)."""
    compact = chat.get("compact") if isinstance(chat.get("compact"), dict) else None
    return [m for m in plain_text.since(compact, msgs) if not m.get("compact_noop")]


def _source_read(chat: dict[str, Any]) -> dict[str, Any]:
    """Agenten skrev resuméet i den gamle samtales fil. Den er læst, så den ikke hentes ind oven i samtalen."""
    try:
        return {"source_mtime": Path(chat["source_path"]).stat().st_mtime} if chat.get("source_path") else {}
    except OSError:
        return {}


def _compact_prompt(focus: str = "") -> str:
    extra = f"\nSærligt fokus ønsket af brugeren: {focus}\n" if focus else ""
    return (
        "[KOMPRIMERING AF SAMTALE — KUN TEKSTSVAR]\n"
        "Brugeren har kørt /compact. Skriv en kort, skarp og struktureret opsummering af samtalen indtil nu, "
        "så en frisk session kan fortsætte arbejdet uden tab af vigtig kontekst.\n"
        "Medtag:\n"
        "- Mål og opgave\n"
        "- Hvad der allerede er lavet/fundet\n"
        "- Vigtige filer, symboler, kommandoer og beslutninger\n"
        "- Åbne udeståender og næste skridt\n"
        f"{extra}"
        "VIGTIGT: Kør INGEN værktøjer, læs/ændr INGEN filer og kør INGEN kommandoer. "
        "Svar udelukkende med selve opsummeringen som ren tekst/Markdown."
    )


def _build_handover_context(chat: dict[str, Any], max_turns: int = 8) -> str:
    msgs = chat.get("messages", [])
    compact = chat.get("compact") if isinstance(chat.get("compact"), dict) else None
    summary = str(compact.get("summary") or "").strip() if compact else ""
    msgs = _messages_since_compact(chat, msgs)
    if chat.get("whole"):
        # Samtalen fortsætter fra et bestemt sted, og agenten har ikke selv set noget af det.
        limit, room, start = 8000, 60_000, len(msgs)
        while start and room > 0:
            start -= 1
            room -= min(limit, len(str(msgs[start].get("content") or "")))
        msgs = msgs[start:]
    else:
        limit, msgs = 1600, msgs[-max_turns:]
    if not msgs and not summary:
        return ""
    lines = [
        "[KONTEKST FRA SAMME OPGAVE — du overtager fra en tidligere model i AI CLI Hub]",
        f"Projektmappe: {chat.get('cwd')}",
        "",
    ]
    if summary:
        lines.append(f"[OPSUMMERING AF TIDLIGERE SAMTALE — fortsæt herfra]\n{summary}\n")
    for m in msgs:
        role = "Bruger" if m["role"] == "user" else f"Assistent ({m.get('provider')}/{m.get('model') or 'default'})"
        text = plain_text.said(m)
        if len(text) > limit:
            text = text[:limit] + "\n...[forkortet]"
        lines.append(f"### {role}:\n{text}\n")
    lines.append("[SLUT PÅ TIDLIGERE KONTEKST — fortsæt opgaven direkte ud fra brugerens nye besked]\n")
    return "\n".join(lines)


def _so_far(chat: dict[str, Any], base: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Samtalen, som den næste agent skal kende den: kun de valgte svar, og det hele, når ingen session husker det."""
    view = branch.visible(chat) if base is None else base
    imp_uid = str(chat.get("imported_uid") or "")
    ext_handover = bool(chat.get("imported_web") or imp_uid.startswith("ext:") or ":remote-" in imp_uid)
    whole = base is not None or ext_handover or any(chat.get(k) for k in ("picks", "branch_of", "panel_of")) or any(map(branch.of_team, view[-1:]))
    compact = chat.get("compact")
    if isinstance(compact, dict) and compact.get("after_id") and not any(m.get("id") == compact["after_id"] for m in view):
        if base is not None or any(m.get("id") == compact["after_id"] for m in chat["messages"]):
            compact = None  # udskæringen ligger før /clear eller /compact, eller de hører til et andet svar
    return {**chat, "messages": view, "whole": whole, "compact": compact}


def said_under_way(chat_id: str, message_id: str) -> tuple[int, dict[str, Any]] | None:
    """Agenten har læst en besked, mens den arbejdede. Den står nu i svaret og er ikke længere i kø. Giver dens plads i køen og beskeden."""
    with CHAT_LOCK:
        chat = load_chat(chat_id)
        found = _queued(chat, message_id)
        if chat:
            save_changes(chat_id, {"queue": [q for q in chat.get("queue") or [] if q["id"] != message_id], "received_ids": [*(chat.get("received_ids") or []), message_id]})
        return found


def _queued(chat: dict[str, Any] | None, message_id: str | None) -> tuple[int, dict[str, Any]] | None:
    return next(((i, q) for i, q in enumerate((chat or {}).get("queue") or []) if q["id"] == message_id), None)


def slip_in(chat: dict[str, Any], item: dict[str, Any]) -> bool:
    """Giver en besked fra køen til den Claude, der er ved at svare. Falsk, når den skal vente, fx fordi den skal til en anden model."""
    run = _ACTIVE_RUNS.get(chat["id"])
    if not run or not run.get("takes") or item.get("error") or item.get("hold") or item.get("now") or item.get("variant") or item.get("advice") or item.get("panel") or item.get("spoken") or item.get("resume") or item.get("ultra"):
        return False
    if (item.get("guest") or "") != (run.get("guest") or ""):
        return False  # ejerens og gæstens arbejde holdes for sig, så gæstens kan stoppes alene
    pid = str(item.get("provider") or run["provider"])
    if pid != run["provider"] or (item.get("surface") or run["surface"]) != run["surface"] or (item.get("cwd") or chat.get("cwd")) != chat.get("cwd"):
        return False
    model = item.get("model") or run["model"]
    if model != run["model"] or _fit_effort(pid, model, str(item.get("effort") or run["effort"])) != run["effort"] or (item.get("mode") or chat.get("mode")) != chat.get("mode"):
        return False
    text, skills = resolve_skills_for_prompt(str(item.get("prompt") or ""), item.get("skill_ids"))
    if text.lstrip().startswith("/"):
        return False  # en kommando til Claude selv virker kun som sin egen besked
    said = {"id": item["id"], "content": text, "attachments": item.get("attachments") or [], "skills": [{"slug": s["slug"], "name": s["name"]} for s in skills], "at": int(time.time())}
    return claude_live.slip(chat["id"], said, _compose_final_prompt({}, text, skills, said["attachments"], False))


def _compose_final_prompt(
    chat: dict[str, Any],
    user_text: str,
    applied_skills: list[dict[str, Any]],
    attachments: list[dict[str, Any]],
    switched_provider: bool,
    extra_note: str = "",
) -> str:
    notes: list[str] = [extra_note]
    if switched_provider:
        notes.append(_build_handover_context(chat))
    if applied_skills:
        skill_lines = ["[AKTIVE SKILLS FOR DENNE BESKED]"]
        for s in applied_skills:
            skill_lines.append(f"- **{s['name']} (`/{s['slug']}`)**: {s['prompt']}")
        notes.append("\n".join(skill_lines))
    parts: list[str] = []
    if attachments and not user_text.strip():
        notes.append("Brugeren har sendt filerne uden tekst. Se på dem, og svar ud fra samtalen. Er det ikke til at vide, hvad brugeren vil, så sig kort, hvad du ser, og spørg.")
    if attachments:
        att_lines = ["[VEDHÆFTEDE FILER / BILLEDER — læs dem direkte hvis relevant]"]
        for a in attachments:
            att_lines.append(f"- {a.get('name')}: {a.get('path')}")
        parts.append("\n".join(att_lines))
    parts.append(user_text)
    return "\n\n".join(parts) + plain_text.note(*notes)


# Claude læser nye beskeder, mens den arbejder. Så skal den også vide, hvad den gør med dem.
UNDER_WAY = """Skriver brugeren en ny besked, mens du arbejder, så forhold dig til den med det samme. Hører den til det, du er i gang med, så tag den med. Er den en selvstændig opgave, så sæt en agent i gang med den i baggrunden, og arbejd selv videre imens. Stop ikke det, du er i gang med, medmindre brugeren beder om det.
Er Ultracode slået til, så del arbejdet op fra begyndelsen, og sæt flere agenter i gang på samme tid, når delene ikke afhænger af hinanden."""
_MAX_ARG = 120_000
CUT_OFF = "*Svaret blev afbrudt.*"


def _global_budget_limits() -> tuple[int, int]:
    """Valgfrie globale standardlofter fra prefs.json (0 = ingen grænse)."""
    try:
        from app import prefs

        with prefs._LOCK:
            data = prefs._load()
            return max(0, int(data.get("budget_limit_turns") or 0)), max(0, int(data.get("budget_limit_tokens") or 0))
    except Exception:
        return 0, 0


def budget_status(chat: dict[str, Any]) -> dict[str, Any]:
    """Hvor meget samtalen har brugt af loftet. Der siges til ved 80 %, og køen venter ved 100 %."""
    g_turns, g_tokens = _global_budget_limits()
    limit_turns = max(0, int(chat.get("budget_limit_turns") or g_turns or 0))
    limit_tokens = max(0, int(chat.get("budget_limit_tokens") or g_tokens or 0))
    vis = branch.visible(chat)
    compact = chat.get("compact") if isinstance(chat.get("compact"), dict) else None
    if compact and not compact.get("summary") and compact.get("after_id"):
        vis = _messages_since_compact(chat, vis)  # samtalen er ryddet, så der tælles forfra
    turns = sum(1 for m in vis if m.get("role") == "assistant" and not m.get("compact_noop"))
    tokens = 0
    for m in vis:
        if m.get("role") != "assistant":
            continue
        u = m.get("usage") or {}
        if isinstance(u, dict):
            tokens += max(0, int(u.get("input_tokens") or 0)) + max(0, int(u.get("output_tokens") or 0))
    # Har brugeren trykket Fortsæt, tælles der derfra. Det gælder ikke længere, når samtalen er ryddet bagefter.
    since = chat.get("budget_from") if isinstance(chat.get("budget_from"), dict) else {}
    if since and since.get("compact") == str((compact or {}).get("after_id") or ""):
        turns, tokens = max(0, turns - int(since.get("turns") or 0)), max(0, tokens - int(since.get("tokens") or 0))
    soft_turns = bool(limit_turns and turns >= int(limit_turns * 0.8))
    soft_tokens = bool(limit_tokens and tokens >= int(limit_tokens * 0.8))
    hard_turns = bool(limit_turns and turns >= limit_turns)
    hard_tokens = bool(limit_tokens and tokens >= limit_tokens)
    hard = hard_turns or hard_tokens
    soft = (soft_turns or soft_tokens) and not hard
    parts: list[str] = []
    if limit_turns and (hard_turns or soft_turns):
        parts.append(f"{turns} af {limit_turns} svar")
    if limit_tokens and (hard_tokens or soft_tokens):
        parts.append(f"{tokens:,} af {limit_tokens:,} tokens".replace(",", "."))
    detail = " og ".join(parts)
    if hard:
        msg = f"Samtalen har nået det loft, du har sat ({detail}). Køen venter. Tryk Fortsæt, hæv loftet, eller fjern det."
    elif soft:
        msg = f"Samtalen nærmer sig det loft, du har sat ({detail})."
    else:
        msg = ""
    return {
        "turns": turns,
        "tokens": tokens,
        "limit_turns": limit_turns,
        "limit_tokens": limit_tokens,
        "soft_reached": soft,
        "hard_reached": hard,
        "paused": bool(chat.get("budget_paused")),
        "message": msg,
    }


def set_budget_limit(chat_id: str, turns: int | None = None, tokens: int | None = None, resume_queue: bool = False) -> dict[str, Any]:
    """Sætter samtalens loft (0 = intet). resume_queue: brugeren vil fortsætte, og der tælles forfra."""
    from app import waiting

    with CHAT_LOCK:
        chat = load_chat(chat_id)
        if not chat:
            raise ValueError("Chat findes ikke")
        changes: dict[str, Any] = {}
        if turns is not None:
            changes["budget_limit_turns"] = max(0, int(turns))
        if tokens is not None:
            changes["budget_limit_tokens"] = max(0, int(tokens))
        if resume_queue:
            used = budget_status({**chat, "budget_from": None})
            compact = chat.get("compact") if isinstance(chat.get("compact"), dict) else {}
            changes["budget_from"] = {"turns": used["turns"], "tokens": used["tokens"], "compact": str(compact.get("after_id") or "")}
        merged = {**chat, **changes}
        st = budget_status(merged)
        if resume_queue or not st["hard_reached"]:
            changes["budget_paused"] = False
            changes["budget_warned"] = False
            line = list(chat.get("queue") or [])
            new_line = [
                afvist.without(q) if (q.get("hold") or {}).get("kind") == "budget" else q
                for q in line
            ]
            if new_line != line:
                changes["queue"] = new_line
        saved = save_changes(chat_id, changes) or merged
    if not changes.get("budget_paused", saved.get("budget_paused")):
        waiting.wake()
    return budget_status(saved)


def budget_hold(reason: str) -> dict[str, Any]:
    """Mærket på en besked, der venter på loftet og ikke på en konto."""
    return {"for": "budget", "kind": "budget", "why": reason, "until": 0}


def _pause_queue_for_budget(chat_id: str, reason: str) -> dict[str, Any]:
    held = budget_hold(reason)
    with CHAT_LOCK:
        chat = load_chat(chat_id) or {}
        line = list(chat.get("queue") or [])
        new_line = [
            {**{k: v for k, v in q.items() if k not in ("now", "given", "error", "advice")}, "hold": held}
            if not q.get("error") and not q.get("hold")  # venter den på en konto, skal den blive ved med det
            else q
            for q in line
        ]
        changes: dict[str, Any] = {"budget_paused": True}
        if new_line != line:
            changes["queue"] = new_line
        saved = save_changes(chat_id, changes) or chat
    return saved


_MAX_WAITING = 2000  # så mange hændelser kan en telefon være bagud
_MAX_STDERR_LINES = 100
_MAX_STDERR_BYTES = 64 * 1024
_MAX_TOOLS_LOG = 400
RETRY_S = 3.0  # pausen, før der prøves igen, når udbyderen har for travlt


def _tell(chat_id: str, event: dict[str, Any] | None) -> None:
    """Fortæller alle sider, der følger svaret, hvad der sker."""
    if event is None:
        return
    line = f"data: {json.dumps(event)}\n\n"
    listeners = _RUN_SUBSCRIBERS.get(chat_id, [])
    for q in list(listeners):
        if q.qsize() >= _MAX_WAITING:  # siden er sat i bero. Den henter det hele på én gang, når den vågner
            listeners.remove(q)
            while not q.empty():
                q.get_nowait()
            q.put_nowait(f"data: {json.dumps({'type': 'resync'})}\n\n")
            q.put_nowait(None)
        else:
            q.put_nowait(line)


RECEIVED = "Beskeden er allerede modtaget"
BUSY = "Der kører allerede et svar i denne chat"


def refusal(why: str) -> str:
    """Det, siden får at vide, når receive ikke tog imod beskeden. Er samtalen optaget, lægger siden den selv i kø."""
    event = {"type": "received"} if why == RECEIVED else {"type": "error", "code": "busy" if why == BUSY else "gone", "message": why}
    return f"data: {json.dumps(event)}\n\n"


def receive(chat_id: str, message_id: str | None, from_queue: bool, changes: dict[str, Any], place: Callable[[dict[str, Any]], None], again: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    """Gemmer en ny besked. Giver samtalen, eller grunden til at beskeden ikke skal sendes alligevel. again: et svar, der fortsætter."""
    with CHAT_LOCK:
        # Læses igen: der kan være lagt en besked i kø eller taget en ud, siden samtalen blev hentet.
        fresh = load_chat(chat_id)
        if fresh is None:
            return {}, "Chat findes ikke"
        if fresh.get("deleted"):
            return {}, "Samtalen er slettet. Hent den frem først."
        # Prøvet én gang til her, hvor intet kan nå ind imellem.
        if message_id and message_id in (fresh.get("received_ids") or []):
            return {}, RECEIVED
        if is_running(chat_id):
            return {}, BUSY
        if handover.old_alive() and _draft_path(chat_id).exists():
            return {}, BUSY  # den anden udgave er lige begyndt på et svar, eller den er gået ned midt i det
        queue = fresh.get("queue") or []
        if from_queue and all(q["id"] != message_id for q in queue):
            return {}, "Beskeden er taget ud af køen"
        if again and fresh.get("resume") != again:
            return {}, "Arbejdet skal ikke fortsætte"
        if message_id:
            changes["received_ids"] = [*(fresh.get("received_ids") or []), message_id]
        if any(q["id"] == message_id for q in queue):  # også når den nye udgave af hubben sender den hertil fra køen
            changes["queue"] = [q for q in queue if q["id"] != message_id]
        if fresh.get("archived") and not again:
            changes["archived"] = 0
        changes["resume"] = None  # det er i gang nu, eller brugeren har selv skrevet videre
        place(fresh)
        return save_changes(chat_id, {**changes, "messages": fresh["messages"]}) or fresh, ""


async def stream_chat_turn(
    chat_id: str,
    raw_prompt: str,
    provider: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    mode: str | None = None,
    cwd: str | None = None,
    skill_ids: list[str] | None = None,
    attachments: list[dict[str, Any]] | None = None,
    surface: str | None = None,
    message_id: str | None = None,
    variant: dict[str, Any] | None = None,
    pick: dict[str, Any] | None = None,
    from_queue: bool = False,
    note: str = "",
    spoken: bool | None = False,
    only_cwd: bool = False,
    ultracode: str | None = None,
    resume: dict[str, Any] | None = None,
    guest: str | None = None,
) -> AsyncGenerator[str, None]:
    """Kører én tur mod valgt CLI+model+mode, streamer SSE-events og gemmer historik + resume-ID.
    resume: et afbrudt svar, der fortsætter (resume.py). Der kommer ingen ny besked fra brugeren.
    note: en besked til agenten, som ikke står i samtalen. only_cwd: findes mappen ikke, så meld fejl i stedet for at bruge samtalens.
    guest: gæsten, der skrev beskeden."""
    from app import gaesterum, guests, resume as carry
    from app.chat_mode import own_files

    guest = (resume.get("guest") if resume else guest) or ""
    usage: dict[str, Any] = {}
    ollama_alias = ""
    saved = load_chat(chat_id) or {}
    is_clear_cmd = bool(re.match(r"/clear(?:\s|$)", raw_prompt.lstrip()))
    want_prov = provider or saved.get("provider")
    want_model = model if model is not None else saved.get("model", "")
    if (
        want_prov == "auto"
        or (resume and resume.get("smart"))
        or (accounts.is_agy(want_prov) and _agy_pool(str(want_model or "")) in ("claude", "both"))
    ):
        from app.usage_manager import get_usage_overview
        if not is_clear_cmd:
            try:
                usage = await get_usage_overview(force_refresh=False)
            except Exception:
                pass
    elif (provider or saved.get("provider")) == "ollama":
        model = (model if model is not None else saved.get("model")) or _provider("ollama").get("default_model") or ""

    # Computeren eller browseren kan være forbundet, længe efter samtalen begyndte. Der spørges her, fordi der skal ventes på svaret.
    can_control = await asyncio.to_thread(_control_hint, saved) if saved and (surface or saved.get("surface")) != "chat" else ""

    if (surface or saved.get("surface")) == "chat" or (variant or {}).get("kind") == "merge":
        from app.chat_mode import learn_codex

        await asyncio.to_thread(learn_codex, _find_bin("codex"), provider or str(saved.get("provider") or ""))

    room = ""  # projektet i gæstens lukkede rum
    if guest and not saved.get("panel_of"):  # når flere spørges på én gang, må ingen af dem røre filer
        try:
            mine = own_files(UPLOADS_DIR / chat_id, attachments or [])
            room = await asyncio.to_thread(guests.room_ready, guest, [a["path"] for a in mine])
        except (gaesterum.RumFejl, OSError) as exc:
            yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': str(exc)})}\n\n"
            return

    # Herfra ventes der ikke på noget, før svaret er sat i gang. Så kan to beskeder ikke starte hver sit svar på samme tid.
    _save_draft(chat_id)
    chat = load_chat(chat_id)
    if not chat:
        yield f"data: {json.dumps({'type': 'error', 'message': 'Chat findes ikke'})}\n\n"
        return
    received = chat.get("received_ids") or []
    if message_id and message_id in received:
        # Browseren mistede forbindelsen og sendte igen. Beskeden er modtaget, og svaret kommer med synkroniseringen.
        yield f"data: {json.dumps({'type': 'received'})}\n\n"
        return
    if handover.resting():  # siden lægger selv beskeden i kø, og den sendes, når hubben er oppe igen
        yield f"data: {json.dumps({'type': 'error', 'code': 'busy', 'message': 'Hubben er ved at genstarte'})}\n\n"
        return
    if is_busy(chat_id):  # også når den gamle udgaves agenter arbejder i samtalen
        yield refusal(BUSY)
        return

    active_provider = accounts.usable(provider or chat.get("provider", "claude-primary"))
    if accounts.gone(active_provider):
        why = "Kontoen er fjernet fra hubben. Vælg en anden til at svare, eller tilføj en konto under Konti." if accounts.get(active_provider) else "Hubben kender ikke den konto, samtalen bruger. Vælg en anden til at svare, eller tilføj kontoen igen under Konti."
        yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': why})}\n\n"
        return
    if accounts.is_paused(active_provider):
        why = "Kontoen er sat på pause. Vælg en aktiv agent, eller genoptag kontoen under Konti og login."
        yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': why})}\n\n"
        return
    active_surface = surface if surface in ("agent", "chat") else chat.get("surface", "agent")
    branch.follow(chat, pick)
    alt: dict[str, Any] | None = None  # et ekstra svar på et spørgsmål, der allerede er svaret på
    if variant:
        try:
            alt = branch.begin(chat, variant, active_provider, active_surface)
        except ValueError as exc:
            yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': str(exc)})}\n\n"
            return
        if alt["kind"] != "edit":
            raw_prompt, attachments, skill_ids = alt["prompt"], alt["attachments"], alt["skill_ids"]
    past = _so_far(chat, alt["base"] if alt else None)
    active_model = model if model is not None else chat.get("model", "")
    active_effort = effort or chat.get("effort", "medium")
    active_mode = mode or chat.get("mode", "auto")
    merging = bool(alt and alt["kind"] == "merge")
    if merging:
        active_surface = "chat"  # et samlet svar er kun tekst
    is_chat = active_surface == "chat"
    many = resume["ultracode"] if resume else chat.get("ultracode") if ultracode is None else ultracode  # kun med, når siden ikke har fået valget gemt
    many = many or active_effort == "ultracode"
    if active_effort == "ultracode":  # en besked fra før 4.20, fx i køen
        active_effort = "xhigh"
    # Chat og agent har hver deres samtale hos udbyderen, så agentens adgang aldrig følger med over i chatten.
    sessions_key = "chat_sessions" if is_chat else "provider_sessions"
    chat_cwd = cwd if (cwd and Path(cwd).is_dir()) else chat.get("cwd", str(HOME / "projects"))
    active_cwd = cwd if cwd and only_cwd else chat_cwd

    # Startet af en gæst, der kun må bruge almindelig chat, eller skrevet af en, der er lukket ind i en af ejerens samtaler.
    visiting = bool(guest) and chat.get("guest_level") != "own" and guests.known(guest)["level"] != "help"
    fenced = chat.get("guest_level") == "own" or visiting

    # Smart: hubben vælger model ud fra opgaven, og hvor meget der er tilbage (smart.py)
    chosen = {"provider": active_provider, "model": active_model, "effort": active_effort}
    # Rådgiveren har skruet ned for netop denne besked (advisor.py). chosen holder det valgte, som samtalen beholder.
    own_effort, own_many = active_effort, many
    waited = _queued(saved, message_id) if from_queue else None
    excluded_providers: set[str] = {str(x) for x in ((waited[1].get("exclude_providers") if waited else None) or ()) if x}
    want = waited[1].get("saving") if waited and not chat.get("own_choice") else None
    lowered: dict[str, str] = {}
    if want:
        efforts = next((m.get("efforts") or [] for m in _provider(active_provider).get("models") or [] if m["id"] == re.sub(r"\[.*\]$", "", active_model)), [])
        lowered = spar.lower(want, _fit_effort(active_provider, active_model, active_effort), efforts, fit_ultracode(active_provider, active_model, active_surface, many))
        active_effort, many = lowered.get("effort", active_effort), lowered.get("ultracode", many)
    # Brugeren har sagt ja til Ultracode til netop denne besked (advisor.py). Det gælder også, når svaret fortsætter.
    once = waited[1].get("ultra") if waited else None
    granted = bool(once or (resume and resume.get("ultra_yes")))
    if once:
        many = once["size"]
    if granted:
        own_many = chat.get("ultracode")
    room_for = _room(usage)
    # Husker, at det er Smart, også når svaret fortsætter efter en genstart, og om der er prøvet med en større model
    clever: dict[str, Any] | None = resume.get("smart") if resume else None
    judged: dict[str, Any] = {}
    if active_provider == "auto":
        slash_auto = re.match(r"/(compact|clear)(?:\s|$)", raw_prompt.lstrip())
        stay_auto = accounts.usable(str(chat.get("last_provider") or "")) if slash_auto and not resume and not variant and chat.get("last_provider") else ""
        if stay_auto and not accounts.gone(stay_auto) and not accounts.is_paused(stay_auto):
            match = next((r for lvl in ("mid", "big", "small") for r in _auto_rows(lvl, fenced, active_surface) if r["provider"] == stay_auto), None)
            if match:
                active_provider, active_model, active_effort = match["provider"], match["model"], match["effort"]
            else:
                active_provider = stay_auto
        if active_provider == "auto":
            judged = {"level": {"best": "big", "fast": "small"}.get(active_model, "")}
            if not judged["level"]:
                retry = bool(alt and alt["kind"] == "retry")
                judged = smart.choose(raw_prompt, attachments, branch.visible(chat) if retry else past["messages"], chat.get("smart"), retry)
                clever = {"level": judged["level"]}
            if once and once.get("provider"):  # ja'et var til Claudes store model
                judged["level"] = "top"
                clever = clever and {"level": "top"}
            want_level = judged["level"]
            order = {"top": ("top", "big", "mid", "small"), "big": ("big", "mid", "small"), "mid": ("mid", "small", "big")}.get(want_level, ("small", "mid", "big"))
            if want_level != "top":
                order = (*order, "top")  # Opus er sidste udvej, når alt andet er brugt op
            pinned = [r for r in _auto_rows("top", fenced, active_surface) if r["provider"] == once["provider"]] if once and once.get("provider") else []
            everyone = pinned or next((rows for lvl in order if (rows := _auto_rows(lvl, fenced, active_surface, excluded_providers))), []) or next((rows for lvl in order if (rows := _auto_rows(lvl, fenced, active_surface))), [])
            if not everyone:
                yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': 'Der er ingen konto til at svare. Log ind på en under Konti.'})}\n\n"
                return
            # Bliv hos den konto, der har samtalen på mellem- eller stort trin, så den ikke skal have det hele fortalt forfra
            stay = str(chat.get("last_provider") or "") if want_level != "small" and judged.get("of") else ""
            busy_for = _busy_for()
            best = smart.pick(pinned, room_for) if pinned else None
            if not best and not pinned:
                for lvl in order:
                    if best := smart.pick(_auto_rows(lvl, fenced, active_surface, excluded_providers), room_for, stay if lvl == want_level else "", busy_for):
                        judged["level"] = lvl
                        if clever:
                            clever = {"level": lvl}
                        break
            best = best or max(everyone, key=room_for)  # alt er brugt op, og det siger udbyderen selv
            active_provider, active_model, active_effort = best["provider"], best["model"], best["effort"]

    agy_cli_model: str | None = None
    agy_cli_effort: str | None = None
    agy_cli_settings: dict[str, Any] | None = None
    agy_pool_switched_label = ""
    if accounts.is_agy(active_provider):
        active_model, active_effort, agy_cli_model, agy_cli_effort = _resolve_agy_cli_target(active_model, active_effort, active_provider)
        agy_cli_settings = _agy_orchestrator_settings(active_model, active_provider)
    else:
        active_effort = _fit_effort(active_provider, active_model, active_effort)
    if chosen["provider"] != "auto":  # Auto bliver ved med at være Auto, så den næste besked også får den bedste
        chosen = {"provider": active_provider, "model": active_model, "effort": own_effort if "effort" in lowered else active_effort}
    # Proaktivt pulje-skift: hvis Claude/GPT-puljen i Antigravity er tom (≥95 %), men Gemini-puljen har plads, skiftes straks til ren Gemini.
    if accounts.is_agy(active_provider) and _agy_pool(active_model) in ("claude", "both"):
        claude_left = room_for({"provider": active_provider, "model": active_model, "part": ""})
        if 0 <= claude_left <= 100 - smart.FULL:
            fb = _agy_gemini_fallback(active_provider, active_model, active_effort, is_chat)
            if fb:
                gem_left = room_for({"provider": active_provider, "model": fb[0], "part": ""})
                if gem_left < 0 or gem_left > 100 - smart.FULL:
                    active_model, active_effort, agy_cli_model, agy_cli_effort, agy_pool_switched_label = fb
                    agy_cli_settings = None

    # Indsæt evt. projekt-instruktioner hvis chatten hører til et projekt
    proj_instr = ""
    try:
        if chat.get("project_id"):
            for p in list_chat_projects():
                if p["id"] == chat["project_id"] and p.get("instructions"):
                    proj_instr = f"Projektet hedder {p['name']}. Brugerens instruks til projektet:\n{p['instructions']}"
                    break
        cleaned_text, applied_skills = (raw_prompt, []) if fenced else resolve_skills_for_prompt(raw_prompt, skill_ids)
    except filer.FilFejl as exc:  # agenten må ikke gå i gang uden det, brugeren har bedt den om
        yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': str(exc)})}\n\n"
        return

    if fenced and (active_surface != "chat" or accounts.family(active_provider) not in ("claude", "codex")):
        # Gemini og lokale modeller kan selv hente sider på ejerens netværk.
        yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': 'I en gæstesamtale kan du bruge Claude og ChatGPT'})}\n\n"
        return
    if active_provider == "ollama" and not is_chat and not is_clear_cmd and not ollama_alias:
        try:
            ollama_alias = await asyncio.to_thread(ollama_manager.prepare_agent, active_model)
        except OllamaError as exc:
            yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': str(exc)})}\n\n"
            return
        # Her blev der ventet. Er der svaret i samtalen imens, passer det, der er læst, ikke mere, og beskeden sendes igen fra køen.
        if is_busy(chat_id) or handover.resting() or (load_chat(chat_id) or chat).get("messages") != chat["messages"]:
            yield refusal(BUSY)
            return
    atts = attachments or []

    # Opdatér titel automatisk fra første brugerbesked
    short = ""
    if not chat["messages"] and chat.get("title") in ("", "Ny opgave"):
        short = (cleaned_text.splitlines() or [plain_text.named(atts)])[0][:56].strip()

    # Afgør om vi skiftede udbyder siden sidst (så sender vi handover-kontekst med!)
    prev_provider = chat.get("last_provider")
    existing_session_id = chat.get(sessions_key, {}).get(active_provider)
    switched_surface = chat.get("last_surface", "agent") != active_surface
    switched_provider = bool(chat["messages"]) and (prev_provider != active_provider or switched_surface or not existing_session_id)
    if alt:
        existing_session_id, switched_provider = alt["sid"] or None, bool(alt["base"]) and not alt["sid"]
    else:
        existing_session_id, switched_provider = branch.session(chat, past["messages"], active_provider, active_surface, existing_session_id, switched_provider)
    if resume and existing_session_id and not carry.session_saved(active_provider, existing_session_id):
        existing_session_id, switched_provider = None, True  # gik ned, før agenten nåede at gemme noget, så den får samtalen fortalt
    apart = False  # ChatGPT kører i gæsternes egen mappe, uden ejerens regler
    if is_chat and accounts.is_codex(active_provider):
        from app.chat_mode import guest_thread

        there = bool(existing_session_id) and not switched_provider and guest_thread(active_provider, existing_session_id)
        apart = there or bool(guest or chat.get("guest"))
        if apart and not there and existing_session_id:
            existing_session_id, switched_provider = None, True  # tråden ligger hos ejeren, så den får samtalen fortalt i en ny
    if active_provider == "ollama" and is_chat:
        switched_provider = False  # hele samtalen sendes med hver gang

    is_claude = accounts.is_claude(active_provider)
    slash_m = re.match(r"/(compact|clear)(?:\s+(.*))?$", cleaned_text.lstrip(), re.S)
    if visiting and slash_m:
        yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': 'Som gæst kan du ikke rydde samtalen eller korte den ned.'})}\n\n"
        return
    can_slash = bool(slash_m) and not resume and not merging and not (alt and alt["kind"] in ("ask", "merge"))
    # Har Claude ikke samtalen i forvejen, er der ikke noget for dens egen kommando at korte ned eller rydde.
    own_command = is_claude and not is_chat and bool(existing_session_id) and not switched_provider
    native_command = slash_m[1] if can_slash and own_command else ""
    hub_command = slash_m[1] if can_slash and not own_command else ""
    compact_focus = (slash_m.group(2) or "").strip() if hub_command == "compact" else ""

    if hub_command == "clear" or (hub_command == "compact" and len(_messages_since_compact(chat, past["messages"])) < 2):
        now = int(time.time())
        used_model = active_model if agy_cli_settings else (agy_cli_model or active_model)
        aside = bool(alt and alt["aside"])
        marks = branch.marks(alt)
        is_clear = hub_command == "clear"
        quick_text = "Samtalen er ryddet. Næste besked begynder forfra." if is_clear else "Samtalen er for kort til at blive kortet ned."
        user_msg = {
            "id": secrets.token_hex(4),
            "mid": message_id or "",
            "role": "user",
            "content": raw_prompt.strip(),
            "skills": [],
            "attachments": atts,
            "provider": active_provider,
            "model": active_model,
            "effort": active_effort,
            "mode": active_mode,
            "surface": active_surface,
            "created_at": now,
            **marks,
            **({} if is_clear else {"compact_noop": True}),
            **({"spoken": True} if spoken else {}),
            **({"guest": guest} if guest else {}),
        }
        answer_id = secrets.token_hex(4)
        asst_msg = {
            "id": answer_id,
            "role": "assistant",
            "content": quick_text,
            "provider": active_provider,
            "model": used_model,
            "effort": active_effort,
            "surface": active_surface,
            "tools": [],
            "steps": [],
            "phases": [],
            "parts": [{"t": "text", "text": quick_text}],
            "thinking": "",
            "duration_ms": 0,
            "usage": {},
            "created_at": now,
            "sid": "",
            **marks,
            **({} if is_clear else {"compact_noop": True}),
        }
        asked = user_msg["id"] if not alt or alt["own"] else alt["of"]
        changes: dict[str, Any] = {"updated_at": now, **({"title": short} if short else {})}
        if not aside and not visiting:
            changes.update(**chosen, **spoerg.before_plan(chat.get("mode", "auto"), active_mode), mode=active_mode, surface=active_surface, cwd=chat_cwd)
        if is_clear:
            changes.update(compact={"summary": "", "after_id": answer_id, "at": now}, provider_sessions={}, chat_sessions={}, told_control="", last_provider=active_provider, last_surface=active_surface)

        def _place_quick(fresh: dict[str, Any]) -> None:
            changes.update(branch.follow(fresh, pick, alt))
            if asked == user_msg["id"]:
                branch.place(fresh["messages"], user_msg)
            branch.place(fresh["messages"], asst_msg)

        received_chat, gone = receive(chat_id, message_id, from_queue, changes, _place_quick, resume)
        if gone:
            yield refusal(gone)
            return
        _draft_path(chat_id).unlink(missing_ok=True)
        yield f"data: {json.dumps({'type': 'start', 'provider': active_provider, 'model': active_model, 'effort': active_effort, 'mode': active_mode, 'surface': active_surface, 'switched_provider': switched_provider, 'skills': user_msg['skills']})}\n\n"
        yield f"data: {json.dumps({'type': 'delta', 'text': quick_text})}\n\n"
        yield f"data: {json.dumps({'type': 'done', 'message': asst_msg, 'title': (received_chat or chat)['title'], 'failed': False})}\n\n"
        return

    prompt_for_model = _compact_prompt(compact_focus) if hub_command == "compact" else cleaned_text
    applied_for_model = [] if hub_command == "compact" else applied_skills
    atts_for_model = [] if (resume or hub_command == "compact") else atts
    if hub_command == "compact":
        past = {**past, "whole": True}  # skal samtalen fortælles, så det hele: resten bliver væk bagefter
    final_prompt = _compose_final_prompt(past, prompt_for_model, applied_for_model, atts_for_model, switched_provider, alt["note"] if alt else "")
    if note and hub_command != "compact":
        final_prompt = (final_prompt + plain_text.note(note)).lstrip()
    command = cleaned_text.lstrip().startswith("/")  # en kommando til Claude selv skal stå alene
    if judged.get("again") and judged["level"] != "small" and not command:
        final_prompt += plain_text.note(smart.AGAIN)
    if clever and clever["level"] != "top" and not clever.get("by") and not command:
        final_prompt += plain_text.note(smart.ASK)
    if is_chat:
        from app.chat_mode import no_mentions

        final_prompt = no_mentions(final_prompt)
        if room and not accounts.is_claude(active_provider) and hub_command != "compact":
            final_prompt += plain_text.note(f"Brugeren har en kopi af projektet {room} i et lukket rum. Kun Claude kan arbejde i det. Kræver opgaven det, så sig, at brugeren kan vælge Claude som model.")
    # Claude og ChatGPT får hubbens egne oplysninger ved siden af beskeden, så de ikke står i samtalen i apperne.
    beside = accounts.is_claude(active_provider) or (accounts.is_codex(active_provider) and not is_chat)
    aloud = speech.SPOKEN if spoken and hub_command != "compact" else ""
    if aloud and not (beside and accounts.is_codex(active_provider)):  # Claude kører videre mellem beskederne, så dér følger den med beskeden
        final_prompt += plain_text.note(aloud)
        aloud = ""
    # Claude har selv et værktøj til at spørge med, når den kan svares, mens den arbejder. De andre skriver spørgsmålet i svaret.
    has_tool = accounts.is_claude(active_provider) and not is_chat and claude_live.enabled() and not chat.get("no_app") and not chat.get("guest")
    hint = "" if has_tool or chat.get("sync_hidden") or merging or (alt and alt["aside"]) or (spoken and not is_claude) or hub_command == "compact" else spoerg.HINT
    hints = "" if hub_command == "compact" else "\n\n".join(t for t in (media.HINT, hint, UNDER_WAY if has_tool and not merging and not (alt and alt["aside"]) else "") if t)
    about = "\n\n".join(t for t in (hints, "" if hub_command == "compact" else proj_instr, aloud) if t)
    if not beside and hub_command != "compact":
        new = switched_provider or not existing_session_id
        final_prompt += plain_text.note(hints if new else "", proj_instr)
    if is_chat or merging or (alt and alt["aside"]) or hub_command == "compact":
        can_control = ""
    # Der siges det én gang.
    helps = accounts.is_claude(active_provider) and not (is_chat or merging or (alt and alt["aside"]) or hub_command == "compact")
    if helps:
        if spar.cheap():
            can_control = "\n\n".join(t for t in (can_control, media.HELPERS) if t)
        elif media.HELPERS in str(chat.get("told_control")):
            can_control = "\n\n".join(t for t in (can_control, media.HELPERS_OFF) if t)
    if not is_chat and not merging and hub_command != "compact" and (way := media.DESCRIBE.get(accounts.family(active_provider))):
        can_control = "\n\n".join(t for t in (can_control, way) if t)
    # Huskelisten er ejerens, så en samtale med en gæst hører ikke om den.
    if not (is_chat or merging or (alt and alt["aside"]) or hub_command == "compact" or guest or chat.get("guest") or chat.get("sync_hidden")):
        can_control = "\n\n".join(t for t in (can_control, media.HUSK) if t)
    told_control = f"{active_provider}:{can_control}"
    if can_control and (switched_provider or not existing_session_id or chat.get("told_control") != told_control):
        if command:
            told_control = ""  # kommandoen skal stå alene, så det siges med næste almindelige besked
        else:
            final_prompt += plain_text.note(can_control)

    stdin_data: bytes | None = None
    if active_provider == "ollama" and is_chat:
        try:
            stdin_data = ollama_manager.chat_request(past, final_prompt, active_model, active_effort, atts_for_model, UPLOADS_DIR / chat_id)
        except OllamaError as exc:
            yield f"data: {json.dumps({'type': 'error', 'code': 'refused', 'message': str(exc)})}\n\n"
            return

    # Gem brugerbesked straks
    now = int(time.time())
    user_msg = {
        "id": secrets.token_hex(4),
        "mid": message_id or "",
        "role": "user",
        "content": raw_prompt.strip(),
        "skills": [{"id": s["id"], "slug": s["slug"], "name": s["name"]} for s in applied_for_model],
        "attachments": atts_for_model,
        "provider": active_provider,
        "model": active_model,
        "effort": active_effort,
        "mode": active_mode,
        "surface": active_surface,
        "created_at": now,
        **branch.marks(alt),
        **({"compact_noop": True} if "compact" in (hub_command, native_command) else {}),
        **({"spoken": True} if spoken else {}),
        **({"guest": guest} if guest else {}),
        **({"saved": lowered} if lowered else {}),
    }
    answer_id = secrets.token_hex(4)
    aside = bool(alt and alt["aside"])
    marks = (resume.get("marks") or {}) if resume else branch.marks(alt)
    changes: dict[str, Any] = {"updated_at": now, **({"title": short} if short else {})}
    if clever and not aside and hub_command != "compact":
        changes["smart"] = {"level": clever["level"], "of": judged.get("of") or (user_msg["id"] if judged else (chat.get("smart") or {}).get("of", ""))}
    elif chat.get("smart") and not aside and not resume and hub_command != "compact":
        changes["smart"] = None  # brugeren har selv valgt
    if granted:  # så hubben ikke tror, det er slået til i Claude-appen (history_manager._ultracode_there)
        changes["ultra_once"] = now
    if not aside and not merging and not resume and not visiting:  # brugeren kan have valgt noget andet til sin næste besked. Og en gæst vælger ikke for ejeren
        changes.update(**chosen, **spoerg.before_plan(chat.get("mode", "auto"), active_mode), mode=active_mode, surface=active_surface, cwd=chat_cwd)
        if ultracode is not None:
            changes.update(ultracode=claude_live.size_of(ultracode) or False, ultracode_at=now)
    # Et ekstra svar har ikke altid sit eget spørgsmål med. Så hører det til det spørgsmål, der allerede står der.
    asked = resume["of"] if resume else user_msg["id"] if not alt or alt["own"] else alt["of"]
    if can_control:
        changes["told_control"] = told_control
    # Det, der skal til for at fortsætte svaret, hvis hubben eller agenten går ned. Skjulte samtaler har en anden, der passer dem.
    how: dict[str, Any] | None = None if aside or merging or chat.get("sync_hidden") or hub_command == "compact" or (active_provider == "ollama" and is_chat) else {
        "of": asked, "provider": active_provider, "model": active_model, "effort": active_effort, "ultracode": many, "mode": active_mode, "surface": active_surface, "cwd": active_cwd, "guest": guest,
        "note": (resume or {}).get("note", note), "marks": marks, "variant": resume["variant"] if resume else alt and {k: alt[k] for k in ("of", "alt", "kind", "aside")},
        "tries": resume["tries"] + 1 if resume else 0, "crashed": bool(resume and (resume.get("crashed") or resume["why"] == "crash")),
        "spoken": bool(spoken), **({"smart": clever} if clever else {}), **({"ultra_yes": True} if granted else {}),
    }

    from_line: tuple[int, dict[str, Any]] | None = None  # beskeden, som den stod i køen. Bliver den afvist, skal den tilbage

    def _place(fresh: dict[str, Any]) -> None:
        nonlocal from_line
        from_line = _queued(fresh, message_id)
        changes.update(branch.follow(fresh, pick, alt))
        if resume:
            carry.announce(fresh["messages"], resume)
        elif asked == user_msg["id"]:
            branch.place(fresh["messages"], user_msg)
        _write_draft(chat_id, asked, {
            "id": answer_id, "role": "assistant", "content": "", "provider": active_provider, "model": active_model,
            "effort": active_effort, "surface": active_surface, "parts": [], "created_at": now, **marks,
        }, how)

    received_chat, gone = receive(chat_id, message_id, from_queue, changes, _place, resume)
    chat = received_chat or chat
    if gone:
        yield refusal(gone)
        return
    # En besked, der er sendt direkte, som den ville stå i køen. Så kan en anden konto tage over, hvis den her siger nej.
    direct = None if from_line or not message_id or note or command else (0, {
        "id": message_id, "created_at": now, "prompt": raw_prompt, **chosen, "mode": active_mode, "surface": active_surface, "cwd": chat_cwd,
        "skill_ids": skill_ids, "attachments": attachments, "spoken": spoken, "guest": guest or None,
    })
    broken = ""  # grunden til, at agenten slet ikke kan startes

    start_event = f"data: {json.dumps({'type': 'start', 'provider': active_provider, 'model': active_model, 'effort': active_effort, 'mode': active_mode, 'surface': active_surface, 'switched_provider': switched_provider, 'skills': user_msg['skills']})}\n\n"

    # Byg kommando + miljø for den valgte CLI og arbejdstilstand (auto / accept-edits / plan / manual)
    env = os.environ.copy()
    from app import styring

    env["AI_HUB_CHAT"] = chat_id  # så kommandoerne til pc og browser ved, hvilken samtale der spørger
    env[styring.PROOF] = styring.proof_for(chat_id)  # og kan se, at det passer
    env["TERM"] = "xterm-256color"
    cmd: list[str] = []

    cli_mode = "plan" if hub_command == "compact" else active_mode
    if accounts.is_claude(active_provider):
        _claude_env(active_provider, env)
        spar.env(env, active_model, own_effort)  # efter det valgte, så en enkelt sænket besked ikke starter Claude forfra
        cmd = [] if is_chat else [
            _find_bin("claude"),
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
        ]
        if is_chat:
            pass
        else:
            cmd.extend(spoerg.flags(cli_mode))
        if existing_session_id and not switched_provider:
            cmd.extend(["--resume", existing_session_id])
        unasked = not granted and (chosen["provider"] == "auto" or bool(clever))  # Smart får kun Ultracode med brugerens ja
        cmd.extend(claude_live.choice(active_model, active_effort, "" if unasked else fit_ultracode(active_provider, active_model, active_surface, many)))
        cmd.extend(["--append-system-prompt", about])
        cmd.extend(["--", final_prompt])  # "--", så en besked må begynde med en bindestreg

    elif active_provider == "ollama" and is_chat:
        cmd = ollama_manager.chat_command()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)

    elif accounts.is_codex(active_provider) or active_provider == "ollama":
        if active_provider == "ollama":
            env["CODEX_HOME"] = str(ollama_manager.codex_home_for(active_model))
        else:
            accounts.environ(active_provider, env)
        codex_bin = _find_bin("codex")
        # "Spørger først": Codex kan ikke spørge her, så den må ikke rette noget
        mode_flags = (
            ["--dangerously-bypass-approvals-and-sandbox"]
            if cli_mode == "auto"
            else ["-c", f'sandbox_mode="{"read-only" if cli_mode in ("plan", "manual") else "workspace-write"}"']  # -s kan ikke bruges sammen med resume
        )
        if existing_session_id and not switched_provider:
            cmd = [
                codex_bin,
                "exec",
                "resume",
                existing_session_id,
                "--json",
                "--skip-git-repo-check",
                *mode_flags,
            ]
        else:
            cmd = [
                codex_bin,
                "exec",
                "--json",
                "--skip-git-repo-check",
                *mode_flags,
                "-C",
                active_cwd,
            ]
        if active_provider == "ollama":
            cmd.extend(ollama_manager.agent_flags(ollama_alias))
        elif active_model:
            cmd.extend(["-m", active_model])
        if active_effort:
            cmd.extend(["-c", f"model_reasoning_effort={active_effort}"])
        if beside:
            cmd.extend(["-c", f"developer_instructions={json.dumps(about, ensure_ascii=False)}"])
        for a in atts_for_model:
            if a.get("path") and re.search(r"\.(png|jpe?g|webp|gif)$", a.get("name") or "", re.I):
                cmd.extend(["-i", a["path"]])
        cmd.extend(["--", final_prompt])  # ellers tager -i beskeden som endnu et billede

    elif accounts.is_agy(active_provider):
        accounts.environ(active_provider, env)
        cmd = [
            _find_bin("agy"),
            "-p",
            final_prompt,
            "--output-format",
            "stream-json",
        ]
        if cli_mode in ("plan", "manual"):  # den kan heller ikke spørge undervejs
            cmd.extend(["--mode", "plan"])
        elif cli_mode == "auto":
            cmd.append("--dangerously-skip-permissions")
        else:
            cmd.extend(["--mode", "accept-edits"])
        if existing_session_id and not switched_provider:
            cmd.extend(["--conversation", existing_session_id])
        if agy_cli_model:
            cmd.extend(["--model", agy_cli_model])
        if agy_cli_effort:
            cmd.extend(["--effort", agy_cli_effort])
        if agy_cli_settings:
            cmd.extend(["--settings", json.dumps(agy_cli_settings, separators=(",", ":"))])

    elif accounts.is_grok(active_provider):
        accounts.environ(active_provider, env)
        env["GROK_SANDBOX"] = "disabled"
        perm_mode = {
            "auto": "bypassPermissions",
            "accept-edits": "acceptEdits",
            "plan": "plan",
            "manual": "default",
        }.get(cli_mode, "bypassPermissions")
        cmd = [
            _find_bin("grok"),
            "-p",
            "--output-format",
            "streaming-messages-json",
            "--include-partial-messages",
            "--sandbox",
            "disabled",
            "--permission-mode",
            perm_mode,
        ]
        if existing_session_id and not switched_provider:
            cmd.extend(["--resume", existing_session_id])
        if active_model:
            cmd.extend(["--model", active_model])
        if active_effort:
            cmd.extend(["--effort", active_effort])
        if about:
            cmd.extend(["--rules", about])
        cmd.extend(["--", final_prompt])
    else:
        broken = f"Ukendt udbyder: {active_provider}"

    if is_chat and active_provider == "ollama":
        run_cwd = str(DATA_DIR)
    elif is_chat:
        # Erstatter agent-kommandoen helt. Miljøet (konto) er sat ovenfor.
        from app.chat_mode import build_command

        run_cwd = str(UPLOADS_DIR / chat_id)
        try:
            cmd = build_command(  # her må ikke ventes: samtalen er først optaget, når svaret er sat i gang
                active_provider,
                _find_bin(accounts.family(active_provider)),
                env,
                final_prompt,
                Path(run_cwd),
                existing_session_id if not switched_provider else None,
                agy_cli_model if accounts.is_agy(active_provider) else active_model,
                agy_cli_effort if accounts.is_agy(active_provider) else active_effort,
                atts,
                (guest, room) if room else None,
                apart,
                not fenced,
            )
            if beside:
                cmd[-2:-2] = ["--append-system-prompt", about]
        except (OSError, ValueError, KeyError) as exc:
            broken = broken or f"Chat kunne ikke startes: {exc}"
    else:
        run_cwd = active_cwd

    in_app = accounts.is_claude(active_provider) and claude_live.enabled() and not chat.get("no_app") and not chat.get("guest") and not visiting and not aside
    temp_prompt_file: Path | None = None
    # Linux tager højst 128 KB i ét argument. Længere beskeder går en anden vej ind.
    if in_app:
        pass  # beskeden sendes for sig
    elif broken:
        pass
    elif len(cmd) > 1 and cmd[-2] == "--" and (len(cmd[-1].encode()) > _MAX_ARG or gaesterum.left_behind()):  # en gæst i et lukket rum kan se, hvad andre programmer er startet med
        stdin_data = cmd[-1].encode()
        cmd = cmd[:-2] if (accounts.is_claude(active_provider) or accounts.is_grok(active_provider)) else [*cmd[:-1], "-"]
    elif accounts.is_agy(active_provider) and len(cmd[2].encode()) > _MAX_ARG:
        note_path = UPLOADS_DIR / chat_id / f"besked-{user_msg['id']}.txt"
        note_path.parent.mkdir(parents=True, exist_ok=True)
        note_path.write_text(cmd[2], encoding="utf-8")
        temp_prompt_file = note_path
        cmd[2] = f"Brugerens besked er for lang til at stå her. Læs hele filen {note_path}, og svar på den, som om den stod her."
    if not is_chat and accounts.args(active_provider) and cmd:
        cmd[1:1] = accounts.args(active_provider)

    t0 = time.time()
    used_model = active_model if agy_cli_settings else (agy_cli_model or active_model)

    run_state: dict[str, Any] = {
        "provider": active_provider,
        "model": active_model,
        "effort": active_effort,
        "mode": active_mode,
        "surface": active_surface,
        "started_at": t0,
        "status": "Tænker..." if is_chat else "Analyserer opgave...",
        "thinking": "",
        "phases": [{
            "key": "analyze",
            "icon": "🔎",
            "title": "Tænker" if is_chat else "Analyserer opgave & kontekst",
            "done": False,
            "started_at": t0,
            "duration_ms": None,
            "items": [],
        }],
        "tasks": [{
            "icon": "🧠",
            "name": "Start",
            "label": "Tænker..." if is_chat else "Analyserer opgave og kontekst...",
            "detail": "",
            "done": False,
            "started_at": t0,
            "duration_ms": None,
        }],
        "partial_text": "",
        "parts": [],
        # Claude kan læse nye beskeder, mens den arbejder. Så venter de ikke i køen (waiting.py)
        "takes": in_app and not is_chat and not alt and not merging and hub_command != "compact",
        "guest": guest,
        "variant": resume["variant"] if resume else alt and {k: alt[k] for k in ("of", "alt", "kind", "aside")},
    }
    story = flow.Flow()
    touched = file_changes.Recorder(active_provider, run_cwd)
    thought = ""
    run_state["parts"] = story.parts
    _ACTIVE_RUNS[chat_id] = run_state

    sub_q: asyncio.Queue[str | None] = asyncio.Queue()
    _RUN_SUBSCRIBERS.setdefault(chat_id, []).append(sub_q)

    def _broadcast(ev_dict: dict[str, Any]) -> None:
        _tell(chat_id, ev_dict)

    def _think(text: str) -> None:
        nonlocal thought
        if len(thought) < 4000:  # begyndelsen gemmes med svaret, og slutningen vises, mens der arbejdes
            thought += text
        run_state["thinking"] = smart.thought(run_state["thinking"] + text)[-4000:]
        run_state["status"] = "Tænker..."
        _broadcast({"type": "thinking", "text": text})

    def _finish_open_steps(close_phases: bool = False) -> None:
        now_t = time.time()
        for s in run_state["tasks"]:
            if not s.get("done"):
                s["done"] = True
                if s.get("started_at") and s.get("duration_ms") is None:
                    s["duration_ms"] = max(0, int((now_t - float(s["started_at"])) * 1000))
        if close_phases:
            for ph in run_state["phases"]:
                if not ph.get("done"):
                    ph["done"] = True
                    if ph.get("started_at") and ph.get("duration_ms") is None:
                        ph["duration_ms"] = max(0, int((now_t - float(ph["started_at"])) * 1000))

    def _push_run_task(label: str, status: str, icon: str = "🔧", name: str = "", detail: str = "") -> dict[str, Any]:
        now_t = time.time()
        _finish_open_steps(close_phases=False)
        step = {
            "icon": icon,
            "name": name or label,
            "label": label,
            "detail": detail[:220],
            "done": False,
            "started_at": now_t,
            "duration_ms": None,
        }
        run_state["tasks"].append(step)
        run_state["tasks"] = run_state["tasks"][-40:]

        # Gruppér i Antigravity-faser
        pkey, picon, ptitle = _classify_phase(name or label, detail)
        phases = run_state["phases"]
        cur_ph = phases[-1] if phases else None
        if cur_ph and cur_ph.get("key") == pkey and not cur_ph.get("done"):
            cur_ph["items"].append({"icon": icon, "label": label, "detail": detail[:220]})
            cur_ph["items"] = cur_ph["items"][-25:]
        else:
            if cur_ph and not cur_ph.get("done"):
                cur_ph["done"] = True
                if cur_ph.get("started_at"):
                    cur_ph["duration_ms"] = max(0, int((now_t - float(cur_ph["started_at"])) * 1000))
            new_ph = {
                "key": pkey,
                "icon": picon,
                "title": ptitle,
                "done": False,
                "started_at": now_t,
                "duration_ms": None,
                "items": [] if pkey == "answer" else [{"icon": icon, "label": label, "detail": detail[:220]}],
            }
            phases.append(new_ph)
            run_state["phases"] = phases[-15:]

        run_state["status"] = f"{ptitle}..."
        _broadcast({"type": "phases", "status": run_state["status"]})
        return step

    def _show_part(at: int | None, status: str = "") -> None:
        """Sender den del af forløbet, der er ny eller ændret."""
        if status:
            run_state["status"] = status
        if at is not None:
            _broadcast({**(story.news(at) or {"type": "phases"}), "status": run_state["status"]})

    def _persist_session_id(sid: str | None) -> None:
        if not sid:
            return
        # Husk alle sessioner, også dem der erstattes ved skift, så synk ikke henter dem ind som nye samtaler.
        uid = f"{active_provider}:{sid}"
        with CHAT_LOCK:
            latest = load_chat(chat_id)
            if latest is None:
                return
            latest_owned = list(latest.get("owned_uids") or [])
            owned = list(dict.fromkeys([*latest_owned, *(chat.get("owned_uids") or []), uid]))
            chat["owned_uids"] = owned
            if aside or hub_command == "compact":
                if uid not in latest_owned:
                    save_changes(chat_id, {"owned_uids": owned})
                return  # samtalen fortsætter i den session, den har i forvejen (eller ryddes først når /compact lykkes)
            ps = dict(latest.get(sessions_key) or {})
            changed = uid not in latest_owned or ps.get(active_provider) != sid
            ps[active_provider] = sid
            chat[sessions_key] = ps
            if changed:
                save_changes(chat_id, {"owned_uids": owned, sessions_key: ps})

    async def _execute_turn_bg() -> None:
        nonlocal used_model, thought, cmd, active_model, active_effort, agy_cli_model, agy_cli_effort, agy_cli_settings
        quiet_mark = smart.Filter()
        bad_result = False  # udbyderen meldte selv en fejl, fx at forbruget er brugt op
        fault = fault_code = ""  # udbyderens egne ord om fejlen
        back_at = 0  # hvornår forbruget kommer igen, når udbyderen siger det
        # Kommandoer til Claude selv giver ikke noget svar. Hubben siger, om det lykkedes.
        command = native_command
        capture_compact = hub_command == "compact"
        compact_text = ""
        done_that = False
        read_now: dict[str, tuple[int, dict[str, Any]]] = {}  # beskeder fra køen, Claude har læst undervejs
        full_text = ""
        tools_log: list[dict[str, Any]] = []
        new_session_id = existing_session_id
        usage_info: dict[str, Any] = {}
        context = ContextUse()
        stderr_lines: list[str] = []
        stderr_bytes = 0
        proc: Any = None
        stderr_task: asyncio.Task[None] | None = None
        stdin_task: asyncio.Task[None] | None = None
        answered = lost = False
        began = active_provider == "ollama" and is_chat  # den siger ikke til, når den går i gang
        retried = False  # prøvet én gang til, fordi udbyderen havde for travlt
        agy_model_fallback = False  # skiftet til tilgængelig agy-model efter gentagen afvisning
        agy_pool_fallback = bool(agy_pool_switched_label)  # skiftet fra Antigravitys Claude-pulje til ren Gemini
        settled = False  # svaret er gemt. Et stop herefter må ikke skrive det en gang til
        draft_lock, draft_no, draft_kept, draft_shut = threading.Lock(), 0, 0, False

        def _draft() -> Callable[[], int]:
            """Kladden, som den er lige nu. Den laves her og skrives i en tråd, og en ældre må aldrig lægges oven på en nyere eller efter svaret."""
            nonlocal draft_no
            draft_no += 1
            mine, data = draft_no, json.dumps({"asked": asked, "message": _answer(story.parts), "how": how})

            def put() -> int:
                nonlocal draft_kept
                with draft_lock:
                    if not draft_shut and mine > draft_kept:
                        _put_draft(chat_id, data)
                        draft_kept = mine
                return len(data)

            return put

        def _drop_draft() -> None:
            nonlocal draft_shut
            with draft_lock:
                draft_shut = True
                _draft_path(chat_id).unlink(missing_ok=True)

        def _add_stderr(chunk: str) -> None:
            nonlocal stderr_bytes
            if not chunk:
                return
            stderr_lines.append(chunk)
            stderr_bytes += len(chunk.encode("utf-8", "replace"))
            while stderr_lines and (len(stderr_lines) > _MAX_STDERR_LINES or stderr_bytes > _MAX_STDERR_BYTES):
                dropped = stderr_lines.pop(0)
                stderr_bytes = max(0, stderr_bytes - len(dropped.encode("utf-8", "replace")))

        def _add_tool(titem: dict[str, Any]) -> None:
            tools_log.append(titem)
            if len(tools_log) > _MAX_TOOLS_LOG:
                del tools_log[:-_MAX_TOOLS_LOG]

        def _said_text() -> str:
            return compact_text if capture_compact else full_text

        def _show_status(text: str) -> None:
            if run_state["status"] != text:
                run_state["status"] = text
                _broadcast({"type": "phases", "status": text})

        def _answer(parts: list[dict[str, Any]]) -> dict[str, Any]:
            return {
                "id": answer_id,
                "role": "assistant",
                "content": full_text.strip(),
                "provider": active_provider,
                "model": used_model,
                "effort": active_effort,
                "surface": active_surface,
                "tools": tools_log,
                "steps": run_state["tasks"],
                "phases": run_state["phases"],
                "parts": parts,
                "thinking": smart.thought(thought).strip()[:4000],
                "duration_ms": int((time.time() - t0) * 1000),
                "usage": context.on(usage_info),
                "created_at": int(time.time()),
                "sid": "" if capture_compact else (new_session_id or ""),
                **touched.saved(),
                **marks,
            }

        async def _keep_draft() -> None:
            """Gemmer det, der er skrevet indtil nu, hvert andet sekund. Sjældnere, når svaret er meget langt."""
            size, before = 0, None
            while True:
                await asyncio.sleep(max(2, size / 200_000))
                state = (len(full_text), len(story.parts), len(run_state["tasks"]), run_state["status"], sum(len(p.get("steps", ())) for p in story.parts))
                if state != before:
                    try:
                        size, before = await asyncio.to_thread(_draft()), state
                    except OSError as exc:
                        print(f"[AI-CLI-Hub] Det halve svar kunne ikke gemmes: {exc}", flush=True)

        def _say(text: str, shows: bool = False) -> None:
            """Noget nyt i svaret. Mærket fra den lille model kommer aldrig med (smart.py)."""
            nonlocal full_text, compact_text
            text = quiet_mark.feed(text)
            if not text:
                return
            if capture_compact:
                compact_text += text
                _show_status("Korter samtalen ned...")
                return
            if shows and not full_text:
                _push_run_task("Skriver svar til dig", "Skriver svar...", icon="✍️", name="Svar")
            full_text += text
            story.text(text)
            run_state["partial_text"] = full_text[-12000:]
            _broadcast({"type": "delta", "text": text})

        def _said_all() -> None:
            """Teksten slutter her, så det, der blev holdt tilbage, kan vises, hvis det ikke var mærket."""
            nonlocal full_text, compact_text
            if rest := quiet_mark.rest():
                if capture_compact:
                    compact_text += rest
                    return
                full_text += rest
                story.text(rest)
                _broadcast({"type": "delta", "text": rest})

        def _try_bigger() -> tuple[dict[str, Any] | None, str]:
            """Fandt den mindre model ikke ud af det, prøver det næste trin op. Højst ét ekstra forsøg pr. besked."""
            if not clever or clever["level"] == "top" or clever.get("by") or not how or bad_result:
                return None, ""
            question = next((m for m in chat["messages"] if m.get("id") == asked), user_msg)
            edited = any(s.get("kind") == "edit" and not s.get("bad") for p in story.parts for s in p.get("steps") or ())
            if not smart.gave_up(str(question.get("content") or ""), full_text, quiet_mark.seen, bool(question.get("attachments")), edited):
                return None, ""
            by = _short_name(active_provider, used_model)
            now = {"provider": active_provider, "model": active_model, "effort": active_effort}
            steps = smart.LEVELS[smart.LEVELS.index(clever["level"]) + 1:] if clever["level"] in smart.LEVELS else ("top",)
            rows: list[dict[str, Any]] = []
            best = None
            next_level = steps[0]
            for lvl in steps:
                cand = smart.bigger(_auto_rows(lvl, fenced, active_surface), now)
                rows = rows or cand
                if best := smart.pick(cand, room_for, active_provider):
                    next_level = lvl
                    break
            if not best:
                return None, smart.line(by, full=bool(rows))
            words = smart.line(by, _short_name(best["provider"], best["model"]) if best["model"] != active_model else by)
            plan = {**how, **{k: best[k] for k in now}, "pid": None, "tries": 0, "crashed": False, "smart": {"level": next_level, "by": by, "line": words}}
            return carry.plan(plan, "smart", answer_id), words

        def _save_answer(again: dict[str, Any] | None = None, gave_up: bool = False, chat_updates: dict[str, Any] | None = None, **extra: Any) -> tuple[dict[str, Any], dict[str, Any]]:
            _finish_open_steps(close_phases=True)
            asst_msg = {**_answer(story.saved()), **({"compact_noop": True} if (capture_compact or command == "compact") and extra.get("failed") else {}), **extra}
            made = media.generated(active_provider, new_session_id, t0)
            if made:
                asst_msg["media"] = made
            if not aside and (not capture_compact or extra.get("compact_boundary")):  # blev samtalen ikke kortet ned, er det stadig den forrige, der kender den
                chat["last_provider"] = active_provider
                chat["last_surface"] = active_surface
            if chat_updates:
                chat.update(chat_updates)
            # Begyndte samtalen med et billede uden tekst, får den navn efter svaret.
            better = plain_text.headline(full_text) if short and not cleaned_text and not extra and not gave_up else ""
            chat["updated_at"] = int(time.time())
            keys = ("messages", "last_provider", "last_surface", "updated_at", "owned_uids", sessions_key)
            with CHAT_LOCK:
                # Beskeder, der er kommet til imens (fx fra Claude-appen), skal blive stående.
                latest = load_chat(chat_id) or chat
                chat["owned_uids"] = list(dict.fromkeys([*(latest.get("owned_uids") or []), *(chat.get("owned_uids") or [])]))
                merged_sessions = dict(latest.get(sessions_key) or {})
                if not aside and (not capture_compact or extra.get("compact_boundary")) and new_session_id:
                    merged_sessions[active_provider] = new_session_id
                elif lost and merged_sessions.get(active_provider) == existing_session_id:
                    merged_sessions.pop(active_provider, None)  # udbyderen har den ikke mere
                chat[sessions_key] = merged_sessions
                chat["messages"] = [m for m in latest["messages"] if m.get("id") != answer_id]
                branch.place(chat["messages"], asst_msg)
                if helped := compact_advice.lighter(chat["messages"], asst_msg):
                    line, less = helped
                    line["content"] = f"Samtalen er kortet ned og er {less} % lettere."
                    line["parts"] = [{**p, "text": line["content"]} if p.get("t") == "text" else p for p in line.get("parts") or []]
                renamed = {"title": better} if better and latest.get("title") == short else {}
                saved = save_changes(chat_id, {**{k: chat[k] for k in keys if k in chat}, **(chat_updates or {}), **renamed, **({"resume": again} if again else {}), **({"smart": {**(latest.get("smart") or {}), "failed": True}} if gave_up else {})}) or chat
                _drop_draft()
                return asst_msg, saved

        def _add(text: str, raw: str = "") -> None:
            nonlocal full_text
            _said_all()
            note = f"\n\n{text}" if full_text else text
            full_text += note
            story.fault(text, raw) if raw else story.text(note)
            _broadcast({"type": "delta", "text": note})

        def _explain(raw: str) -> dict[str, Any]:
            """Skriver under svaret, hvorfor det ikke blev færdigt. Udbyderens egne ord kan foldes ud."""
            who = _provider(active_provider).get("name") or "Agenten"
            no = afvist.look(active_provider, who, raw, fault_code, back_at)
            cmd_kind = command or hub_command
            if cmd_kind:
                small = re.search(r"no(?:t enough)? messages", raw, re.I)
                no["da"] = " ".join(filter(None, ("Samtalen er for kort til at blive kortet ned." if small else f"Samtalen blev ikke {'kortet ned' if cmd_kind == 'compact' else 'ryddet'}.", no["da"])))
                no["en"] = " ".join(filter(None, ("The conversation is too short to be shortened." if small else f"The conversation was not {'shortened' if cmd_kind == 'compact' else 'cleared'}.", no["en"])))
            elif not no["da"]:
                no.update(da="Svaret blev ikke færdigt på grund af en fejl." if full_text else f"{who} svarede med en fejl.", en="The answer was not finished because of an error." if full_text else f"{who} answered with an error.")
            _add(f"⚠️ {no['da']}", raw or no["da"])
            return no

        def _apply_budget(saved: dict[str, Any]) -> None:
            if aside or chat.get("sync_hidden") or capture_compact:
                return
            st = budget_status(saved)
            if not (st["hard_reached"] or st["soft_reached"]):
                if saved.get("budget_warned") or saved.get("budget_paused"):
                    save_changes(chat_id, {"budget_warned": False, "budget_paused": False})
                return
            if st["hard_reached"]:
                _pause_queue_for_budget(chat_id, st["message"])
                _broadcast({"type": "budget", "status": {**st, "paused": True}})
            elif not saved.get("budget_warned"):
                save_changes(chat_id, {"budget_warned": True})
                _broadcast({"type": "budget", "status": st})

        async def _refused(no: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], bool, bool]:
            """Kontoen tager ikke imod mere. Det, der ikke blev gjort noget ved, kommer tilbage i køen, som venter.
            Har Smart valgt kontoen, og er der en anden ledig, sendes det til den i stedet. Til sidst: er beskeden selv der igen, og er den på vej til en anden."""
            nonlocal settled
            run_state["takes"] = False
            gone, back = [], []
            whole = False
            asked_for = str((from_line or (0, {}))[1].get("provider") or chosen["provider"])
            tried = excluded_providers | {active_provider}
            other = asked_for == "auto" and no["why"] in (afvist.USED_UP, afvist.BUSY) and any(_auto_rows(lvl, fenced, active_surface, tried) for lvl in smart.LEVELS)
            if not alt and not resume and not aside and not merging and not chat.get("imported_uid"):  # en samtale fra appen har beskederne i sin egen fil
                note_part = story.parts.pop()
                gone = story.unread(read_now)
                sent = from_line or (direct if other else None)
                whole = bool(sent and not tools_log and not any(p["t"] != "text" or p["text"].strip() for p in story.parts))
                story.parts.append(note_part)
                back = [read_now[i] for i in gone] + ([sent] if whole and sent else [])
                gone += [message_id] if whole else []

            def _is_auto(item: dict[str, Any]) -> bool:
                return (item.get("provider") or chosen["provider"]) == "auto"

            moves = other and any(_is_auto(item) for _, item in back)
            asst_msg, saved = ({**_answer(story.saved()), "failed": True}, chat) if whole else _save_answer(failed=True)
            if back:
                with CHAT_LOCK:
                    fresh = load_chat(chat_id) or {}
                    line = afvist.put_back(fresh.get("queue") or [], back, afvist.mark(active_provider, no))
                    if moves:
                        ids = {item["id"] for _, item in back if _is_auto(item)}
                        line = [{**afvist.without(q), "exclude_providers": sorted(tried)} if q["id"] in ids else q for q in line]
                    saved = save_changes(chat_id, {
                        "queue": line,
                        "received_ids": [i for i in fresh.get("received_ids") or [] if i not in gone], "rev": int(fresh.get("rev") or 0) + 1,
                        **({"messages": [m for m in fresh.get("messages") or [] if m.get("id") not in (asked, answer_id)]} if whole else {}),
                    }) or saved
                    if whole:
                        _drop_draft()
                claude_live.unread(chat_id, gone)
            settled = True
            if moves:
                run_state["next"] = True
            waits = await asyncio.to_thread(afvist.hold, active_provider, no, chat_id, asked_for)
            if moves:
                no["da"], no["en"] = f"{no['da']} En anden konto tager over.", f"{no['en']} Another account takes over."
            elif waits:
                no["da"], no["en"] = f"{no['da']} Køen venter.", f"{no['en']} The queue is waiting."
            return asst_msg, saved, whole, whole and moves

        async def _failed(no: dict[str, Any]) -> None:
            """Gemmer et svar, der gik galt, og siger det til siden og telefonen."""
            nonlocal settled
            asst_msg, saved, back, moved = await _refused(no) if no["why"] else (*_save_answer(failed=True), False, False)
            settled = True
            _broadcast({"type": "done", "message": asst_msg, "title": saved["title"], "failed": True, **({"more": True} if moved else {})})
            if chat.get("sync_hidden") or saved.get("guest") or moved:
                return  # flyttet til en anden konto: den siger til, når svaret er klart
            if no["why"] and afvist.told_before(active_provider) and back:
                push.mark(chat_id, failed=True)  # den forrige i køen har lige sagt det samme
            else:
                push.answer_done(chat_id, saved["title"], {**asst_msg, "content": sprog.pick(no["da"], no["en"])}, failed=True)

        keeper = asyncio.create_task(_keep_draft())

        try:
            if broken:
                raise RuntimeError(broken)
            if agy_pool_switched_label:
                _show_status(f"Claude-kvoten i Antigravity er brugt op — bruger {agy_pool_switched_label} i stedet.")
            # Det, brugeren selv sender, skal altid svares. De ekstra agenter kan vente længere.
            # Er samtalens Claude allerede åben, er der ikke noget at vente på.
            if not (in_app and claude_live.is_open(chat_id)):
                await ram_guard.wait_for_room(_show_status, 120 if chat.get("panel_of") or chat.get("part_of") else 20)
            while True:
                if in_app:
                    proc = await claude_live.start_turn(chat, active_provider, cmd, run_cwd, env, (new_session_id if retried else None if switched_provider else existing_session_id), _show_status)
                    if lowered or granted:  # bagefter står den på det valgte igen, også for den, der skriver i Claude-appen
                        back = "" if chosen["provider"] == "auto" or clever else fit_ultracode(active_provider, active_model, active_surface, own_many)
                        claude_live.restore(chat_id, claude_live.choice(active_model, own_effort if "effort" in lowered else active_effort, back), after_work=granted)
                else:
                    proc = await asyncio.create_subprocess_exec(
                        *ram_guard.spare(cmd),
                        cwd=run_cwd,
                        env=env,
                        stdin=asyncio.subprocess.DEVNULL if stdin_data is None else asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        limit=64 * 1024 * 1024,
                        start_new_session=True,  # sin egen gruppe, så Stop kan ramme det hele
                    )
                _RUNNING_PROCS[chat_id] = proc
                if how:
                    how["pid"] = carry.process(proc.pid)
                    await asyncio.to_thread(_draft())
                    if in_app and not retried:
                        proc.live.begins(how)
                # Holdes samtalen åben, følger claude_live selv hjælperne, for de kan arbejde videre efter svaret.
                helpers = None if in_app or not accounts.is_claude(active_provider) else Helpers()
                if helpers:
                    RUN_HELPERS[chat_id] = helpers

                async def _write_stdin() -> None:
                    assert proc is not None and proc.stdin is not None
                    try:
                        proc.stdin.write(stdin_data or b"")
                        await proc.stdin.drain()
                        proc.stdin.close()
                    except (BrokenPipeError, ConnectionResetError):
                        pass  # programmet stoppede selv og siger hvorfor

                stdin_task = None if stdin_data is None else asyncio.create_task(_write_stdin())

                async def _read_stderr() -> None:
                    assert proc is not None and proc.stderr is not None
                    while True:
                        try:
                            line = await proc.stderr.readline()
                        except ValueError:  # en linje, der er længere end grænsen
                            continue
                        if not line:
                            break
                        _add_stderr(line.decode("utf-8", errors="replace"))

                stderr_task = asyncio.create_task(_read_stderr())
                assert proc.stdout is not None

                while True:
                    await asyncio.sleep(0)  # kommer der meget på én gang, skal resten af hubben stadig nå at svare
                    try:
                        raw_line = await proc.stdout.readline()
                    except ValueError:  # en linje, der er længere end grænsen
                        continue
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(ev, dict):
                        continue
                    began = began or ev.get("subtype") == "init" or ev.get("type") == "thread.started" or ev.get("event") == "init"
                    answered = answered or "result" in (ev.get("type"), ev.get("event")) or ev.get("type") in ("turn.completed", "turn.failed")
                    await touched.see(ev)
                    if helpers:
                        helpers.see(ev)

                    # --- CLAUDE & GROK STREAM-JSON PARSER ---
                    if accounts.is_claude(active_provider) or accounts.is_grok(active_provider):
                        context.claude(ev)
                        etype = ev.get("type")
                        if etype == "hub_said":
                            _said_all()
                            answered = False  # svaret er først færdigt, når det nye også er gjort
                            if fault:  # det gik galt før den nye besked, og det skal stå der
                                _explain(fault)
                                fault = fault_code = ""
                            item = ev["item"]
                            at = story.said(item)
                            put = _draft()

                            def _taken() -> tuple[int, dict[str, Any]] | None:
                                try:
                                    put()  # før den tages ud af køen, så den aldrig kan blive væk. I ét træk, så et stop ikke kan komme imellem
                                except OSError:
                                    pass
                                return said_under_way(chat_id, item["id"])

                            if place := await asyncio.to_thread(_taken):
                                read_now[item["id"]] = place
                            _broadcast({"type": "part", "at": at, "part": story.parts[at], "status": "Tænker..."})
                            run_state["status"] = "Tænker..."
                        elif etype == "system" and ev.get("subtype") == "init":
                            new_session_id = ev.get("session_id") or new_session_id
                            _persist_session_id(new_session_id)
                            used_model = run_state["used"] = ev.get("model") or used_model
                            _broadcast({"type": "meta", "model": used_model, "session_id": new_session_id})
                        elif etype == "rate_limit_event":
                            info = ev.get("rate_limit_info") or {}
                            usage_manager.claude_heard(active_provider, info)
                            back_at = int(info.get("resetsAt") or 0) if info.get("status") == "rejected" else back_at
                        elif etype == "conversation_reset":
                            done_that = done_that or command == "clear"
                        elif command == "compact" and etype == "system" and (ev.get("compact_result") or ev.get("subtype") == "compact_boundary"):
                            done_that = ev.get("compact_result") != "failed"
                            fault = "" if done_that else str(ev.get("compact_error") or "Error")
                        elif etype == "system" and ev.get("status") == "compacting":
                            _show_status("Korter samtalen ned...")
                        elif etype == "system" and ev.get("subtype") == "compact_boundary":
                            _show_status("Tænker...")
                        elif ev.get("parent_tool_use_id"):
                            for blk in (ev.get("message") or {}).get("content") or [] if etype == "assistant" else ():
                                if isinstance(blk, dict) and blk.get("type") == "tool_use":
                                    _show_part(story.helper(ev["parent_tool_use_id"], str(blk.get("name")), blk.get("input")))
                        elif etype == "user":
                            found = (ev.get("message") or {}).get("content")
                            for blk in found if isinstance(found, list) else ():
                                if isinstance(blk, dict) and blk.get("type") == "tool_result":
                                    _show_part(story.end(str(blk.get("tool_use_id")), blk.get("content"), bool(blk.get("is_error")), spoerg.told(ev, str(blk.get("tool_use_id")))), "Tænker...")
                        elif etype == "stream_event":
                            inner = ev.get("event") or {}
                            delta = inner.get("delta") or {}
                            opened = inner.get("content_block") or {}
                            if opened:
                                _said_all()
                            if opened.get("type") == "text" and _said_text() and not _said_text().endswith("\n"):
                                # Et nyt afsnit. Uden luft imellem ville de to tekster løbe sammen.
                                if capture_compact:
                                    compact_text += "\n\n"
                                else:
                                    full_text += "\n\n"
                                    story.text("\n\n")
                                    _broadcast({"type": "delta", "text": "\n\n"})
                            elif opened.get("type") == "tool_use":
                                _show_part(story.begin(str(opened.get("id")), str(opened.get("name"))), "Arbejder...")
                            elif delta.get("type") == "text_delta" and delta.get("text"):
                                _say(delta["text"], True)
                            elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                                tchunk = delta["thinking"]
                                _think(tchunk)
                        elif etype == "assistant":
                            msg = ev.get("message") or {}
                            if ev.get("error") or (command and not done_that):  # Claudes eget program skriver her, hvad der gik galt. Det er ikke svaret
                                fault = " ".join(str(b.get("text") or "") for b in msg.get("content") or [] if isinstance(b, dict)).strip() or fault or str(ev.get("error") or "Error")
                                fault_code = str(ev.get("error") or "")
                                continue
                            fault = fault_code = ""  # den kom videre alligevel
                            used_model = msg.get("model") if msg.get("model") not in (None, "", "<synthetic>") else used_model
                            for blk in msg.get("content") or []:
                                btype = blk.get("type")
                                if btype == "tool_use":
                                    tname = str(blk.get("name", "tool"))
                                    tinp = str(blk.get("input", ""))[:300]
                                    titem = {"name": tname, "input": tinp}
                                    _add_tool(titem)
                                    icon, cat_label, st_txt = _classify_tool_step(tname, tinp)
                                    _push_run_task(cat_label, st_txt, icon=icon, name=tname, detail=tinp[:140])
                                    _show_part(story.begin(str(blk.get("id") or ""), tname, blk.get("input")))
                                    _broadcast({"type": "tool", "tool": titem})
                                elif flow.said(blk):
                                    note = flow.said(blk)
                                    _said_all()
                                    _say(("\n\n" if _said_text() and not _said_text().endswith("\n") else "") + note)
                                    _said_all()
                                    thought = thought.replace(note, "")  # står nu i svaret, ikke også under tankerne
                                elif btype == "text" and blk.get("text") and not _said_text() and not quiet_mark.held and not quiet_mark.cut:
                                    _say(blk["text"])
                        elif etype == "error":
                            fault = afvist.plain(ev.get("message") or ev.get("error")) or fault or "Error"
                            bad_result = True
                        elif etype == "result":
                            if not began and ("No conversation found" in str(ev.get("errors")) or "session not found" in str(ev.get("errors")).lower()):
                                lost = True  # Sessionen findes ikke mere. Så begyndes der en ny, som får den fortalt
                                _add_stderr(" ".join(map(str, ev["errors"])))
                            new_session_id = "" if lost else ev.get("session_id") or new_session_id
                            _said_all()
                            bad_result = bool(ev.get("is_error"))
                            # Stopper brugeren svaret i Claude-appen, melder Claude det også som en fejl.
                            if bad_result and not lost and not str(ev.get("terminal_reason") or "").startswith("aborted"):
                                fault = str(ev.get("result") or "") or fault or " ".join(map(str, ev.get("errors") or [])) or str(ev.get("subtype") or "Error")
                                fault_code = f"{fault_code} {ev.get('api_error_status') or ''}"
                            elif bad_result:
                                fault = ""
                            elif command and ev.get("result") and not done_that:
                                fault = fault or str(ev["result"])
                            elif ev.get("result") and not fault and not _said_text() and not quiet_mark.cut:
                                _say(ev["result"])
                                _said_all()
                            before, usage_info = usage_info, dict(ev.get("usage") or {})
                            if ev.get("total_cost_usd") is not None:
                                usage_info["cost_usd"] = round(float(ev["total_cost_usd"]), 4)
                            for key, value in before.items():  # der blev skrevet undervejs, så svaret er lavet i flere omgange
                                if isinstance(value, (int, float)) and isinstance(usage_info.get(key, 0), (int, float)):
                                    usage_info[key] = round(usage_info.get(key, 0) + value, 4)

                    # --- OLLAMA CHAT (app/ollama_chat.py) ---
                    elif active_provider == "ollama" and is_chat:
                        etype = ev.get("type")
                        if etype == "status":
                            run_state["status"] = ev["text"]
                            _broadcast({"type": "phases", "status": ev["text"]})
                        elif etype == "thinking":
                            _think(ev["text"])
                        elif etype == "delta":
                            if capture_compact:
                                compact_text += ev["text"]
                                _show_status("Korter samtalen ned...")
                            else:
                                if not full_text:
                                    _push_run_task("Skriver svar til dig", "Skriver svar...", icon="✍️", name="Svar")
                                full_text += ev["text"]
                                story.text(ev["text"])
                                run_state["partial_text"] = full_text[-12000:]
                                _broadcast({"type": "delta", "text": ev["text"]})
                        elif etype == "result":
                            usage_info = ev.get("usage") or {}
                            if ev.get("cut"):
                                story.text("\n\n*Svaret stoppede her, fordi modellen ikke kan huske mere. Vælg en længere hukommelse under Konti og login.*")
                                full_text += "\n\n*Svaret stoppede her, fordi modellen ikke kan huske mere. Vælg en længere hukommelse under Konti og login.*"

                    # --- CODEX EXEC --JSON PARSER ---
                    elif accounts.is_codex(active_provider) or active_provider == "ollama":
                        etype = ev.get("type")
                        if etype == "thread.started":
                            new_session_id = ev.get("thread_id") or new_session_id
                            _persist_session_id(new_session_id)
                            _broadcast({"type": "meta", "model": used_model, "session_id": new_session_id})
                        elif etype in ("item.completed", "item.started"):
                            item = ev.get("item") or {}
                            itype = str(item.get("type") or "")
                            if itype == "agent_message" and item.get("text"):
                                _say(("\n\n" if _said_text() and not _said_text().endswith("\n") else "") + item["text"], True)
                                _said_all()
                            elif itype == "reasoning" and item.get("text"):
                                _think(str(item["text"]) + "\n")
                            elif etype == "item.started" and itype in ("command_execution", "mcp_tool_call", "file_change", "web_search"):
                                detail = str(item.get("command") or item.get("tool") or item.get("path") or item.get("query") or "")[:300]
                                titem = {"name": itype, "input": detail}
                                _add_tool(titem)
                                icon, cat_label, st_txt = _classify_tool_step(itype, detail)
                                _push_run_task(cat_label, st_txt, icon=icon, name=itype, detail=detail[:140])
                                _show_part(story.begin(str(item.get("id") or ""), _codex_name(item), _codex_input(item)))
                                _broadcast({"type": "tool", "tool": titem})
                            elif etype == "item.completed" and itype in ("command_execution", "mcp_tool_call", "file_change", "web_search"):
                                _finish_open_steps()
                                key = str(item.get("id") or "")
                                story.begin(key, _codex_name(item), _codex_input(item))
                                failed = item.get("exit_code") not in (None, 0) or item.get("status") == "failed"
                                _show_part(story.end(key, item.get("aggregated_output"), failed), "Tænker...")
                        elif etype == "turn.completed":
                            usage_info = ev.get("usage") or {}
                        elif etype == "turn.failed":
                            bad_result = True
                            fault = afvist.plain(ev.get("error"))

                    # --- ANTIGRAVITY (AGY) STREAM-JSON PARSER ---
                    elif accounts.is_agy(active_provider):
                        context.agy(ev)
                        usage_info = context.spent
                        ename = ev.get("event")
                        if ename == "init":
                            new_session_id = ev.get("conversation_id") or new_session_id
                            _persist_session_id(new_session_id)
                            _broadcast({"type": "meta", "model": used_model, "session_id": new_session_id})
                        elif ename == "step_update":
                            su = ev.get("step_update") or {}
                            stype = str(su.get("step_type", ""))
                            sstate = str(su.get("state", "")).upper()
                            if stype == "agent_response" and su.get("text_delta"):
                                _say(su["text_delta"], True)
                            elif stype in ("thought", "thinking") and su.get("text_delta"):
                                tchunk = su["text_delta"]
                                _think(tchunk)
                            elif stype not in ("user_input", "agent_response", "thought", "thinking", ""):
                                info = su.get("tool_info") or {}
                                tool = str(su.get("tool_name") or info.get("name") or stype)
                                detail = str(su.get("title") or su.get("tool_name") or su.get("summary") or "")[:300]
                                agy_step = str(su.get("step_index", ""))
                                if sstate == "ACTIVE":
                                    _said_all()
                                    titem = {"name": stype, "input": detail}
                                    _add_tool(titem)
                                    icon, cat_label, st_txt = _classify_tool_step(stype, detail)
                                    _push_run_task(detail or cat_label, st_txt, icon=icon, name=stype, detail=detail[:140])
                                    at = story.begin(agy_step, tool, info.get("parameters") or detail)
                                    # Geminis egen forklaring på en kommando er ikke med her, kun i dens egen fil
                                    if tool == "run_command":
                                        story.describe(agy_step, await asyncio.to_thread(agy_helpers.said, active_provider, new_session_id, (info.get("parameters") or {}).get("CommandLine")))
                                    _show_part(at)
                                    _broadcast({"type": "tool", "tool": titem})
                                elif sstate in ("DONE", "COMPLETED", "ERROR", "FAILED"):
                                    _finish_open_steps()
                                    out = re.sub(r"^Command exited with code \d+\.\s*Command output:\s*", "", str(info.get("output") or ""))
                                    _show_part(story.end(agy_step, out, sstate in ("ERROR", "FAILED")), "Tænker...")
                        elif ename == "result":
                            res = ev.get("result") or {}
                            new_session_id = res.get("conversation_id") or new_session_id
                            _said_all()
                            if res.get("error") or str(res.get("status") or "").upper() == "ERROR":
                                bad_result = True
                                fault = afvist.plain(res.get("error")) or "Error"
                            if res.get("response") and not _said_text() and not quiet_mark.cut:
                                _say(res["response"])
                                _said_all()

                _said_all()
                if quiet_mark.cut:
                    if capture_compact:
                        compact_text = smart.tidy(compact_text)
                    else:
                        full_text = smart.tidy(full_text)
                        if story.parts and story.parts[-1]["t"] == "text":
                            story.parts[-1]["text"] = smart.tidy(story.parts[-1]["text"])
                await proc.wait()
                # Noget, programmet har ladet køre videre, kan holde dem åbne for altid.
                await asyncio.wait([t for t in (stderr_task, stdin_task) if t], timeout=5)
                rc = proc.returncode or 0
                raw_err = fault or "".join(stderr_lines)[-1500:].strip()
                # Kun når intet er sagt eller gjort endnu. Ellers kunne arbejdet blive lavet to gange.
                untouched = not (full_text or compact_text or tools_log or read_now or story.parts or command or lost)
                agy_bad_model = accounts.is_agy(active_provider) and _is_agy_invalid_model(raw_err)
                agy_claude_used_up = (
                    accounts.is_agy(active_provider)
                    and not agy_pool_fallback
                    and untouched
                    and (rc > 0 or bad_result or fault)
                    and not handover.resting()
                    and _agy_pool(active_model) in ("claude", "both")
                    and afvist.reason(raw_err, fault_code) == afvist.USED_UP
                )
                pool_pick = None
                if agy_claude_used_up:
                    cand_fb = _agy_gemini_fallback(active_provider, active_model, active_effort, is_chat)
                    if cand_fb:
                        gem_left = room_for({"provider": active_provider, "model": cand_fb[0], "part": ""})
                        if gem_left < 0 or gem_left > 100 - smart.FULL:
                            pool_pick = cand_fb
                can_retry_same = (
                    not pool_pick
                    and not retried
                    and untouched
                    and (rc > 0 or bad_result or fault)
                    and not handover.resting()
                    and not (active_provider == "ollama" and is_chat)
                    and (afvist.is_transient(raw_err, fault_code) or agy_bad_model)
                )
                fallback_pick = None
                if (
                    not pool_pick
                    and not can_retry_same
                    and agy_bad_model
                    and not agy_model_fallback
                    and untouched
                    and (rc > 0 or bad_result or fault)
                    and not handover.resting()
                ):
                    fallback_pick = _pick_agy_fallback_model(
                        raw_err,
                        requested_effort=active_effort,
                        failed_model=agy_cli_model or active_model,
                        account=active_provider,
                    )
                if not pool_pick and not can_retry_same and not fallback_pick:
                    break
                for t in (stderr_task, stdin_task):
                    if t and not t.done():
                        t.cancel()
                stderr_task = stdin_task = proc = None
                RUN_HELPERS.pop(chat_id, None)
                _RUNNING_PROCS.pop(chat_id, None)
                if pool_pick:
                    agy_pool_fallback = True
                    fb_base, fb_eff, fb_cli, fb_cli_eff, fb_label = pool_pick
                    cmd = _swap_cli_model_arg(cmd, fb_cli, drop_settings=bool(agy_cli_settings))
                    active_model, active_effort, agy_cli_model, agy_cli_effort, agy_cli_settings = fb_base, fb_eff, fb_cli, fb_cli_eff, None
                    used_model = run_state["used"] = fb_cli
                    _show_status(f"Claude-kvoten i Antigravity er brugt op — skifter til {fb_label}...")
                elif fallback_pick:
                    agy_model_fallback = True
                    fb_base, fb_eff, fb_cli, fb_label = fallback_pick
                    cmd = _swap_cli_model_arg(cmd, fb_cli, drop_settings=bool(agy_cli_settings))
                    active_model, active_effort, agy_cli_model, agy_cli_settings = fb_base, fb_eff, fb_cli, None
                    used_model = run_state["used"] = fb_cli
                    _show_status(f"Skifter til {fb_label}...")
                else:
                    retried = True
                    _show_status(
                        "Modellen svarede ikke — prøver igen om lidt..."
                        if agy_bad_model
                        else "Der er for travlt lige nu. Prøver igen om lidt..."
                    )
                    await asyncio.sleep(RETRY_S)
                fault = fault_code = ""
                stderr_lines.clear()
                stderr_bytes = 0
                bad_result = answered = False
                began = False
                quiet_mark = smart.Filter()
                context = ContextUse()
                usage_info = {}
            if new_session_id and not capture_compact and (accounts.is_codex(active_provider) or (active_provider == "ollama" and not is_chat)):
                await asyncio.to_thread(context.codex, active_provider, new_session_id)
            # Stoppet af systemet (f.eks. fordi hukommelsen slap op), eller Claude gik selv ned. Brugerens eget stop når aldrig hertil.
            died = lost or (
                began
                and not answered
                and (
                    rc < 0
                    or (rc > 0 and accounts.is_claude(active_provider) and getattr(proc, "died", True))
                    or (
                        rc > 0
                        and (accounts.is_codex(active_provider) or accounts.is_agy(active_provider) or accounts.is_grok(active_provider))
                        and not bad_result
                        and not fault
                        and not afvist.reason("".join(stderr_lines))
                    )
                )
            )
            if capture_compact:
                summary = compact_text.strip()
                err_txt = "".join(stderr_lines)[-1500:].strip()
                if rc > 0 or died or bad_result or bool(fault) or not summary:
                    await _failed(_explain(fault or err_txt or ("Tomt svar" if not summary else f"CLI afsluttede med kode {rc}")))
                    return
                new_session_id = ""
                full_text = compact_advice.DONE
                story.parts.clear()
                story.parts.append({"t": "text", "text": full_text, "summary": summary})
                _broadcast({"type": "delta", "text": full_text})
                asst_msg, saved = _save_answer(compact_boundary=True, chat_updates={
                    **_source_read(chat),
                    "compact": {"summary": summary, "after_id": answer_id, "at": int(time.time())},
                    "provider_sessions": {},
                    "chat_sessions": {},
                    "told_control": "",
                })
                _broadcast({"type": "done", "message": asst_msg, "title": saved["title"], "failed": False})
                if not chat.get("sync_hidden"):
                    None if saved.get("guest") else push.answer_done(chat_id, saved["title"], asst_msg, failed=False)
                return
            again = carry.plan(how, "crash", answer_id) if died and not carry.refused(fault or "".join(stderr_lines)) else None
            if again:
                _add(CUT_OFF)
                asst_msg, saved = _save_answer(again, interrupted=True)
                run_state["next"] = True
                _broadcast({"type": "done", "message": asst_msg, "title": saved["title"], "failed": False})
                return  # køen sætter fortsættelsen i gang om lidt
            in_the_app = getattr(proc, "in_app", False)
            done_extra: dict[str, Any] = {}
            if command and not fault and not full_text and not rc and not died and not in_the_app:
                if done_that or (command == "clear" and new_session_id != existing_session_id):
                    if command == "compact":
                        _add(compact_advice.DONE)
                        done_extra = {"compact_boundary": True}
                    else:
                        _add("Samtalen er ryddet. Næste besked begynder forfra.")
                        # Den nye samtale ved ikke noget endnu, og de andre agenter skal heller ikke huske det gamle.
                        done_extra = {"chat_updates": {"compact": {"summary": "", "after_id": answer_id, "at": int(time.time())}, "provider_sessions": {active_provider: new_session_id}, "chat_sessions": {}, "told_control": ""}}
                else:
                    fault = "Error"
            if in_the_app:
                fault = ""
            failed = rc > 0 or died or bool(fault)
            err_txt = "".join(stderr_lines)[-1500:].strip()
            if failed and (fault or (afvist.reason(err_txt) and not lost and not (active_provider == "ollama" and is_chat))):
                await _failed(_explain(fault or err_txt))
                return
            if not failed and full_text and not command and not in_the_app:
                await asyncio.to_thread(afvist.lift, active_provider)

            if active_provider == "ollama" and is_chat and rc > 0:
                # Beskeden er skrevet til mennesker, så den vises, som den er. Et stop fra brugeren er negativt.
                note_txt = f"⚠️ {''.join(stderr_lines).strip() or 'Ollama svarede ikke.'}"
                note_txt = f"\n\n{note_txt}" if full_text else note_txt
                full_text += note_txt
                story.text(note_txt)
                _broadcast({"type": "delta", "text": note_txt})
            elif not full_text and (rc != 0 or lost):
                failed = True
                full_text = f"⚠️ {_provider(active_provider).get('name') or 'Agenten'} svarede med en fejl:\n```\n{err_txt or f'CLI afsluttede med kode {rc}'}\n```"
                story.text(full_text)
                _broadcast({"type": "delta", "text": full_text})

            elif failed and (stderr_lines or rc < 0):
                note_txt = f"\n\n⚠️ Svaret blev afbrudt:\n```\n{err_txt or 'Agentens program stoppede uventet'}\n```"
                full_text += note_txt
                story.text(note_txt)
                _broadcast({"type": "delta", "text": note_txt})

            again, words = (None, "") if failed or in_the_app or command else _try_bigger()
            if words and not again:  # der er ingen større at prøve med, så svaret bliver stående, og det bliver sagt
                said = {"content": full_text.strip(), "parts": story.saved()}
                carry.add_line(said, words)
                asst_msg, saved = _save_answer(gave_up=True, **said)
                _apply_budget(saved)
                _broadcast({"type": "done", "message": asst_msg, "title": saved["title"], "failed": False})
                None if saved.get("guest") else push.answer_done(chat_id, saved["title"], asst_msg)
                return
            if again:
                asst_msg, saved = _save_answer(again, gave_up=True)
                run_state["next"] = True
                _broadcast({"type": "done", "message": asst_msg, "title": saved["title"], "failed": False, "more": True})
                return  # køen sætter den store model i gang nu, og den siger til, når svaret er klart
            if is_chat and not full_text and rc == 0 and not in_the_app:
                full_text = "Der kom intet svar. Skulle der bruges en fil eller et system, så skift til Agent under skrivefeltet."
                story.text(full_text)
                _broadcast({"type": "delta", "text": full_text})

            asst_msg, saved = _save_answer(**done_extra, **({"failed": True} if failed else {}))
            if not failed and not command and not in_the_app:
                _apply_budget(saved)
            _broadcast({"type": "done", "message": asst_msg, "title": saved["title"], "failed": failed})
            if not chat.get("sync_hidden") and not in_the_app:
                None if saved.get("guest") else push.answer_done(chat_id, saved["title"], asst_msg, failed=failed)
        except asyncio.CancelledError:
            if settled:
                raise
            # Det, der nåede at komme, må ikke gå tabt. Heller ikke, når det kun er arbejdstrin.
            closing = bool(run_state.get("closing"))
            _add(CUT_OFF if closing else "*Stoppet.*")
            again = carry.plan(how, "restart", answer_id) if closing else None
            _save_answer(again, **{"interrupted" if closing else "stopped": True})
            if closing and not again and not chat.get("sync_hidden") and not chat.get("part_of"):
                push.mark(chat_id, failed=True)
            raise
        except Exception as exc:
            message = str(exc)
            if isinstance(exc, FileNotFoundError):  # ellers står der kun "No such file or directory"
                if not os.path.isdir(run_cwd):
                    message = f"Mappen {run_cwd} findes ikke. Vælg en anden mappe, og send igen."
                elif not shutil.which(cmd[0], path=env.get("PATH")):
                    message = f"Programmet {os.path.basename(cmd[0])} er ikke installeret i hubben. Det skal installeres, før denne agent kan bruges."
            _add(f"⚠️ {message}")
            try:
                await _failed({"why": "", "da": message, "en": message, "until": 0})
            except OSError as err:  # kladden bliver liggende og lægges ind i samtalen senere
                print(f"[AI-CLI-Hub] Svaret kunne ikke gemmes: {err}", flush=True)
        finally:
            if proc and proc.returncode is None:
                _halt(proc)
            for task in (keeper, stderr_task, stdin_task):
                if task:
                    task.cancel()
            if temp_prompt_file:
                try:
                    temp_prompt_file.unlink(missing_ok=True)
                except OSError:
                    pass
            RUN_HELPERS.pop(chat_id, None)
            _RUNNING_PROCS.pop(chat_id, None)
            _ACTIVE_RUNS.pop(chat_id, None)
            _RUN_TASKS.pop(chat_id, None)
            for q in list(_RUN_SUBSCRIBERS.pop(chat_id, [])):
                q.put_nowait(None)
            if run_state.get("next"):
                from app import waiting

                waiting.wake()

    # Begynder med det samme: stoppes et svar, før det er begyndt, bliver der ikke ryddet op efter det, og samtalen er optaget for altid.
    _RUN_TASKS[chat_id] = asyncio.Task(_execute_turn_bg(), loop=asyncio.get_running_loop(), eager_start=True)

    # Lukker browseren, fortsætter baggrundsopgaven uforstyrret.
    yield start_event
    async for chunk in _listen(chat_id, sub_q):
        yield chunk


def tell_panel(chat_id: str) -> None:
    """Fortæller, hvor langt hver agent er, når flere arbejder på det samme."""
    if run := _ACTIVE_RUNS.get(chat_id):
        _tell(chat_id, {"type": "panel", "panel": run["panel"], "status": run["status"]})


async def watch_panel(chat_id: str) -> None:
    """Følger agenternes egne skjulte samtaler, så der på hver linje står, hvad agenten laver lige nu."""
    while run := _ACTIVE_RUNS.get(chat_id):
        news = False
        for row in run["panel"]["agents"]:
            if row["state"] == "run" and (own := _ACTIVE_RUNS.get(row.get("run", ""))):
                doing = run_doing(own).rstrip(".… ")
                doing = "Skriver" if doing.startswith("Skriver") else "Tænker" if doing.startswith("Analyserer") else doing
                last = next(iter((own.get("parts") or [])[-1:]), {})
                step = next(({k: s.get(k) for k in ("kind", "label", "detail", "now")} for s in reversed(last.get("steps") or []) if not s.get("done")), None)
                news = news or (row.get("now"), row.get("step")) != (doing, step)
                row.update(now=doing, step=step)
        if news:
            tell_panel(chat_id)
        await asyncio.sleep(0.5)


async def follow_run(chat_id: str) -> AsyncGenerator[str, None]:
    """Følger et svar, der allerede er i gang: først det, der er sket, og så resten direkte."""
    run = _ACTIVE_RUNS.get(chat_id)
    if run is None:
        yield f"data: {json.dumps({'type': 'idle'})}\n\n"
        return
    sub_q: asyncio.Queue[str | None] = asyncio.Queue()
    _RUN_SUBSCRIBERS.setdefault(chat_id, []).append(sub_q)
    snapshot = json.dumps({"type": "snapshot", "run": run})
    yield f"data: {snapshot}\n\n"
    async for chunk in _listen(chat_id, sub_q):
        yield chunk


async def _listen(chat_id: str, sub_q: asyncio.Queue[str | None]) -> AsyncGenerator[str, None]:
    try:
        while True:
            try:
                chunk = await asyncio.wait_for(sub_q.get(), timeout=20.0)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            if chunk is None:
                break
            yield chunk
    finally:
        subs = _RUN_SUBSCRIBERS.get(chat_id)
        if subs and sub_q in subs:
            subs.remove(sub_q)


def _append_message(chat_id: str, message: dict[str, Any], **changes: Any) -> None:
    with CHAT_LOCK:
        chat = load_chat(chat_id)
        if chat:
            save_changes(chat_id, {**changes, "messages": [*chat["messages"], message], "updated_at": int(time.time())})


async def stream_team_turn(
    chat_id: str,
    task_prompt: str,
    agents: list[dict[str, Any]],
    strategy: str = "pipeline",
    cwd: str | None = None,
    attachments: list[dict[str, Any]] | None = None,
    pick: dict[str, Any] | None = None,
) -> AsyncGenerator[str, None]:
    """Kører 2-3 agenter i samme opgave (pipeline eller parallelt) og samler alt i chatten."""
    chat = load_chat(chat_id)
    if not chat or handover.resting() or is_running(chat_id):
        message = "Chat findes ikke" if not chat else "Hubben er ved at genstarte" if handover.resting() else "Der kører allerede et svar i denne chat"
        yield f"data: {json.dumps({'type': 'error', 'code': 'busy' if chat else 'gone', 'message': message})}\n\n"
        return

    active_cwd = cwd if (cwd and Path(cwd).is_dir()) else chat.get("cwd", str(HOME / "projects"))
    changes: dict[str, Any] = {**branch.follow(chat, pick), "resume": None}
    before = plain_text.note(_build_handover_context(_so_far(chat)))
    if not chat["messages"] and chat.get("title") in ("", "Ny opgave"):
        changes["title"] = task_prompt.splitlines()[0][:56].strip()

    # Gem brugerens samlede team-opgave
    _append_message(chat_id, {
        "id": secrets.token_hex(4),
        "role": "user",
        "content": task_prompt.strip(),
        "attachments": attachments or [],
        "provider": "team",
        "model": f"{len(agents)} agenter",
        "created_at": int(time.time()),
    }, **changes)

    roles = [ag.get("role") or f"Agent {i + 1}" for i, ag in enumerate(agents)]
    rows: list[dict[str, Any]] = [
        {"alt": f"t{i}", "provider": ag.get("provider", ""), "name": _provider(ag.get("provider", "")).get("name") or ag.get("provider", ""), "role": role, "state": "wait"}
        for i, (ag, role) in enumerate(zip(agents, roles))
    ]
    _ACTIVE_RUNS[chat_id] = {
        "provider": agents[0].get("provider", ""), "model": "", "mode": agents[0].get("mode", "auto"), "surface": "agent",
        "started_at": time.time(), "status": "Agenterne arbejder", "thinking": "", "phases": [], "tasks": [], "partial_text": "", "parts": [], "panel": {"team": True, "agents": rows},
    }

    async def _run_agent_single(row: dict[str, Any], ag: dict[str, Any], prompt_text: str) -> dict[str, Any]:
        problem, tmp_id = "", ""
        final_msg: dict[str, Any] | None = None
        ag_effort = str(ag.get("effort") or "")
        try:
            tmp_id = create_chat(
                title=row["role"],
                cwd=active_cwd,
                provider=ag.get("provider", "claude-primary"),
                model=ag.get("model", ""),
                effort=ag_effort or "medium",
                mode=ag.get("mode", "auto"),
                project_id=chat.get("project_id") or "",
            )["id"]
            save_changes(tmp_id, {"no_app": True, "sync_hidden": True, "part_of": chat_id})  # slettes igen om lidt
            row["run"] = tmp_id
            async for chunk in stream_chat_turn(
                tmp_id,
                prompt_text + before,
                provider=ag.get("provider"),
                model=ag.get("model") or None,
                effort=ag_effort or None,
                mode=ag.get("mode", "auto"),
                cwd=active_cwd,
                attachments=attachments,
            ):
                if '"type": "error"' in chunk:
                    problem = str(json.loads(chunk.strip()[5:]).get("message") or "")
        except asyncio.CancelledError:
            await cancel_and_wait(tmp_id)  # det halve svar kommer med
        except Exception as exc:
            problem = f"Agenten kunne ikke startes: {exc}"
        try:
            final_msg = next((m for m in reversed((load_chat(tmp_id) or {}).get("messages", [])) if m["role"] == "assistant"), None) if tmp_id else None
            if tmp_id:
                delete_chat(tmp_id)
        except (OSError, ValueError) as exc:
            problem = problem or str(exc)
        return final_msg or {
            "id": secrets.token_hex(4),
            "role": "assistant",
            "content": f"⚠️ {problem}" if problem else "(Intet svar fra agent)",
            "failed": True,
            "provider": ag.get("provider", ""),
            "model": ag.get("model", ""),
            "created_at": int(time.time()),
        }

    def _edited_files(msg: dict[str, Any]) -> set[str]:
        """Finder filer, hold-agenten har redigeret i denne tur (normaliseret ift. active_cwd)."""
        found: set[str] = set()
        base = Path(active_cwd).resolve()

        def _norm(raw: str) -> str:
            p = raw.strip()
            if not p:
                return ""
            try:
                rp = Path(p) if os.path.isabs(p) else (base / p)
                rp = rp.resolve()
                return str(rp.relative_to(base)) if base in rp.parents else str(rp)
            except OSError:
                return os.path.normpath(p)

        for f in (msg.get("changed") or {}).get("files") or ():
            if isinstance(f, dict) and f.get("p"):
                if norm := _norm(str(f["p"])):
                    found.add(norm)
        for part in msg.get("parts") or ():
            if not isinstance(part, dict):
                continue
            for st in part.get("steps") or ():
                if isinstance(st, dict) and st.get("kind") == "edit" and st.get("detail") and not st.get("bad"):
                    if norm := _norm(str(st["detail"])):
                        found.add(norm)
        return found

    parallel_edits: dict[str, list[str]] = {}

    async def _member(idx: int, ag: dict[str, Any], prompt_text: str) -> str:
        """Én agents del af opgaven. Svaret lægges i samtalen, så snart det er der. Giver det, den næste skal vide."""
        row, t0 = rows[idx], time.time()
        row.update(state="run", now="Tænker")
        tell_panel(chat_id)
        msg = await _run_agent_single(row, ag, prompt_text)
        if strategy == "parallel":
            for path in _edited_files(msg):
                holders = parallel_edits.setdefault(path, [])
                if row["role"] not in holders:
                    holders.append(row["role"])
        text = str(msg.get("content") or "")
        msg.update(agent_role=row["role"], sid="")  # sessionen kender kun agentens egen del
        _append_message(chat_id, msg)
        row.update(state="stopped" if msg.get("stopped") else "failed" if msg.get("failed") else "done", ms=int((time.time() - t0) * 1000))
        tell_panel(chat_id)
        _tell(chat_id, {"type": "agent_done", "index": idx, "message": msg})
        if (me := asyncio.current_task()) and me.cancelling():  # stoppet: den næste agent skal ikke i gang
            raise asyncio.CancelledError
        return "[Agenten fejlede og har ikke afleveret noget. Den kan have nået at ændre noget, så se selv efter.]" if msg.get("failed") else text

    async def _work() -> None:
        watcher = asyncio.create_task(watch_panel(chat_id))
        try:
            if strategy == "parallel":
                await asyncio.gather(*(_member(i, ag, (
                    f"[DU ER AGENT '{role}' I ET MULTI-AGENT TEAM]\n"
                    f"Projektmappe: {active_cwd}\n"
                    f"Din specifikke rolle: {ag.get('instructions') or role}\n\n"
                    f"Fælles opgave:\n{task_prompt}"
                )) for i, (ag, role) in enumerate(zip(agents, roles))))
                conflicts = {p: who for p, who in sorted(parallel_edits.items()) if len(who) >= 2}
                if conflicts:
                    lines = "\n".join(f"- `{p}` ({', '.join(who)})" for p, who in conflicts.items())
                    warn_text = (
                        f"⚠️ **Flere agenter har rettet i den samme fil**\n"
                        f"Den enes rettelser kan have slettet den andens i `{active_cwd}`:\n{lines}\n\n"
                        "Se filerne igennem, før du fortsætter."
                    )
                    warn_msg = {
                        "id": secrets.token_hex(4),
                        "role": "assistant",
                        "content": warn_text,
                        "parts": [{"t": "text", "text": warn_text}],
                        "provider": "team",
                        "model": "",
                        "conflict": True,
                        "conflict_files": conflicts,
                        "created_at": int(time.time()),
                    }
                    _append_message(chat_id, warn_msg)
                    _tell(chat_id, {"type": "team_conflict", "files": conflicts, "message": warn_msg})
            else:
                # Pipeline (stafet): hver agent bygger videre på forrige agents resultat
                prior_summary = ""
                for idx, (ag, role) in enumerate(zip(agents, roles)):
                    p = (
                        f"[DU ER TRIN {idx + 1}/{len(agents)}: '{role}' I ET MULTI-AGENT TEAM]\n"
                        f"Projektmappe: {active_cwd}\n"
                        f"Din rolle: {ag.get('instructions') or role}\n\n"
                        f"Hovedopgave:\n{task_prompt}\n"
                    )
                    if prior_summary:
                        p += f"\n[RESULTAT FRA FORRIGE AGENT(ER)]:\n{prior_summary[-4500:]}\n"
                    raw_txt = await _member(idx, ag, p)
                    prior_summary += f"\n--- {role} ---\n{raw_txt[:2200]}\n"
            lost = not any(r["state"] == "done" for r in rows)
            fresh_title = str((load_chat(chat_id) or chat).get("title") or "")
            push.answer_done(chat_id, fresh_title, {"content": "Ingen af agenterne kunne løse opgaven" if lost else "Agenterne er færdige", "duration_ms": push.LONG_ENOUGH * 1000}, failed=lost)
            _tell(chat_id, {"type": "team_done"})
        except Exception as exc:
            print(f"[AI-CLI-Hub] Holdet af agenter gik i stå: {exc!r}", flush=True)
            _tell(chat_id, {"type": "error", "message": str(exc)})
        finally:
            watcher.cancel()
            _ACTIVE_RUNS.pop(chat_id, None)
            _RUN_TASKS.pop(chat_id, None)
            for q in _RUN_SUBSCRIBERS.pop(chat_id, []):
                q.put_nowait(None)

    # Holdet arbejder videre, selv om telefonen bliver låst.
    sub_q: asyncio.Queue[str | None] = asyncio.Queue()
    _RUN_SUBSCRIBERS.setdefault(chat_id, []).append(sub_q)
    _RUN_TASKS[chat_id] = asyncio.Task(_work(), loop=asyncio.get_running_loop(), eager_start=True)
    yield f"data: {json.dumps({'type': 'team_start', 'strategy': strategy, 'agents': agents})}\n\n"
    async for chunk in _listen(chat_id, sub_q):
        yield chunk
