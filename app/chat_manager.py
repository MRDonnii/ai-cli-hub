from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, AsyncGenerator

from app.skills_manager import resolve_skills_for_prompt

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
CHATS_DIR = DATA_DIR / "chats"
UPLOADS_DIR = DATA_DIR / "uploads"
PROJECTS_FILE = DATA_DIR / "chat_projects.json"
LOCAL_BIN = HOME / ".local" / "bin"

DEFAULT_CHAT_PROJECTS: list[dict[str, Any]] = [
    {"id": "ha", "name": "Home Assistant", "icon": "🏠", "color": "#38bdf8", "cwd": str(HOME / "projects" / "Home Assistant"), "instructions": ""},
    {"id": "server", "name": "Server & Docker", "icon": "🖥️", "color": "#a78bfa", "cwd": str(HOME / "projects" / "Server"), "instructions": ""},
    {"id": "apps", "name": "Apps & Udvikling", "icon": "🚀", "color": "#34d399", "cwd": str(HOME / "work"), "instructions": ""},
    {"id": "general", "name": "Generelt", "icon": "💬", "color": "#94a3b8", "cwd": str(HOME / "projects"), "instructions": ""},
]


def list_chat_projects() -> list[dict[str, Any]]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if PROJECTS_FILE.exists():
        try:
            data = json.loads(PROJECTS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    PROJECTS_FILE.write_text(json.dumps(DEFAULT_CHAT_PROJECTS, indent=2, ensure_ascii=False), encoding="utf-8")
    return list(DEFAULT_CHAT_PROJECTS)


def _save_chat_projects(items: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = PROJECTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PROJECTS_FILE)


def upsert_chat_project(
    name: str,
    icon: str = "📁",
    color: str = "#60a5fa",
    cwd: str = "",
    instructions: str = "",
    project_id: str | None = None,
) -> dict[str, Any]:
    items = list_chat_projects()
    if project_id:
        for p in items:
            if p["id"] == project_id:
                p["name"] = name.strip() or p["name"]
                p["icon"] = (icon or "📁").strip()[:4]
                p["color"] = color or "#60a5fa"
                p["cwd"] = cwd or p.get("cwd", str(HOME / "projects"))
                p["instructions"] = instructions.strip()
                _save_chat_projects(items)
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
    _save_chat_projects(items)
    return item


def reorder_chat_projects(order: list[str]) -> list[dict[str, Any]]:
    items = list_chat_projects()
    by_id = {p["id"]: p for p in items}
    reordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pid in order:
        if pid in by_id and pid not in seen:
            reordered.append(by_id[pid])
            seen.add(pid)
    for p in items:
        if p["id"] not in seen:
            reordered.append(p)
    _save_chat_projects(reordered)
    return reordered


def delete_chat_project(project_id: str) -> bool:
    items = list_chat_projects()
    new_items = [p for p in items if p["id"] != project_id]
    if len(new_items) == len(items):
        return False
    from app import sources

    sources.hide("projects", [k for p in items if p["id"] == project_id for k in p.get("sources") or []])
    _save_chat_projects(new_items)
    # Flyt evt. chats i dette projekt til "uden projekt"
    if CHATS_DIR.exists():
        for f in CHATS_DIR.glob("*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                if c.get("project_id") == project_id:
                    c["project_id"] = ""
                    _save_chat(c)
            except Exception:
                continue
    return True

_MODELS_CACHE: tuple[float, dict[str, Any]] | None = None
_MODELS_TTL = 600
_RUNNING_PROCS: dict[str, asyncio.subprocess.Process] = {}
_ACTIVE_RUNS: dict[str, dict[str, Any]] = {}
_RUN_TASKS: dict[str, asyncio.Task[Any]] = {}
_RUN_SUBSCRIBERS: dict[str, list[asyncio.Queue[str | None]]] = {}


def get_active_run(chat_id: str) -> dict[str, Any] | None:
    return _ACTIVE_RUNS.get(chat_id)


def get_active_runs_summary() -> list[dict[str, Any]]:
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
        })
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
    return out


def _classify_tool_step(name: str, detail: str = "") -> tuple[str, str, str]:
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


def _discover_codex_models() -> list[dict[str, Any]]:
    cache_file = HOME / ".codex" / "models_cache.json"
    cfg_file = HOME / ".codex" / "config.toml"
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
    return result


def _discover_agy_models() -> list[dict[str, Any]]:
    agy_bin = _find_bin("agy")
    raw_pairs: list[tuple[str, str]] = []
    try:
        proc = subprocess.run([agy_bin, "models"], capture_output=True, text=True, timeout=12)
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
    except Exception:
        pass
    if not raw_pairs:
        raw_pairs = [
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
        ]
    return _group_agy_raw_models(raw_pairs)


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


def _resolve_agy_cli_target(model_id: str | None, effort: str | None) -> tuple[str, str, str, str | None]:
    """Omsætter (base_model, effort) eller legacy variant-ID til præcist agy --model uden --effort-konflikt."""
    catalog = get_model_catalog(force_refresh=False)
    agy_prov = next((p for p in catalog.get("providers", []) if p.get("id") == "agy"), None)
    agy_models = {m["id"]: m for m in (agy_prov.get("models") if agy_prov else [])}

    raw_model = (model_id or "").strip() or (agy_prov.get("default_model") if agy_prov else "gemini-4-neon")
    raw_effort = (effort or "medium").strip().lower()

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


def get_model_catalog(force_refresh: bool = False) -> dict[str, Any]:
    global _MODELS_CACHE
    now = time.time()
    if not force_refresh and _MODELS_CACHE and (now - _MODELS_CACHE[0] < _MODELS_TTL):
        return _MODELS_CACHE[1]

    claude_models = [
        {
            "id": "claude-opus-5-6",
            "label": "Claude Opus 5.6",
            "efforts": ["low", "medium", "high", "xhigh", "max"],
            "default_effort": "medium",
        },
        {
            "id": "claude-sonnet-5-5",
            "label": "Claude Sonnet 5.5",
            "efforts": ["low", "medium", "high", "xhigh", "max"],
            "default_effort": "medium",
        },
        {
            "id": "claude-haiku-4-5",
            "label": "Claude Haiku 4.5",
            "efforts": ["low", "medium", "high"],
            "default_effort": "medium",
        },
    ]
    codex_models = _discover_codex_models()
    agy_models = _discover_agy_models()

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
            {
                "id": "claude-primary",
                "name": "Claude (Primary)",
                "vendor": "Anthropic",
                "color": "#d97757",
                "default_model": "claude-sonnet-5-5",
                "efforts": ["low", "medium", "high", "max"],
                "default_effort": "medium",
                "models": claude_models,
            },
            {
                "id": "claude-secondary",
                "name": "Claude (Secondary)",
                "vendor": "Anthropic",
                "color": "#c084fc",
                "default_model": "claude-sonnet-5-5",
                "efforts": ["low", "medium", "high", "max"],
                "default_effort": "medium",
                "models": claude_models,
            },
            {
                "id": "codex",
                "name": "Codex / GPT (Primary)",
                "vendor": "OpenAI",
                "color": "#10a37f",
                "default_model": codex_models[0]["id"] if codex_models else "gpt-6.3-astra",
                "efforts": ["low", "medium", "high", "xhigh"],
                "default_effort": "medium",
                "models": codex_models,
            },
            {
                "id": "codex-2",
                "name": "Codex / GPT (Secondary)",
                "vendor": "OpenAI",
                "color": "#14b8a6",
                "default_model": codex_models[0]["id"] if codex_models else "gpt-6.3-astra",
                "efforts": ["low", "medium", "high", "xhigh"],
                "default_effort": "medium",
                "models": codex_models,
            },
            {
                "id": "agy",
                "name": "Antigravity (agy)",
                "vendor": "Google",
                "color": "#60a5fa",
                "default_model": agy_models[0]["id"] if agy_models else "gemini-4-neon",
                "efforts": ["low", "medium", "high", "xhigh"],
                "default_effort": "medium",
                "models": agy_models,
            },
        ]
    }
    for prov in catalog["providers"]:
        prov["chat_name"] = {"claude-primary": "Claude", "claude-secondary": "Claude (Secondary)", "codex": "ChatGPT", "codex-2": "ChatGPT (Konto 2)", "agy": "Gemini"}.get(prov["id"], prov["name"])
        # Antigravity har også agent-modeller og Claude. De hører ikke til i Gemini-chatten.
        prov["chat_models"] = [m["id"] for m in prov["models"] if prov["id"] != "agy" or (m["id"].startswith("gemini") and "orchestrator" not in m["id"])]
    _MODELS_CACHE = (now, catalog)
    return catalog


def _chat_path(chat_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{6,24}", chat_id):
        raise ValueError("Ugyldigt chat-ID")
    return CHATS_DIR / f"{chat_id}.json"


def _save_chat(chat: dict[str, Any]) -> None:
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    p = _chat_path(chat["id"])
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(chat, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def load_chat(chat_id: str) -> dict[str, Any] | None:
    p = _chat_path(chat_id)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


# Listen hentes hvert halvandet sekund, så uændrede filer læses ikke igen.
_LIST_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


def list_chats() -> list[dict[str, Any]]:
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for f in CHATS_DIR.glob("*.json"):
        try:
            st = f.stat()
            hit = _LIST_CACHE.get(f.name)
            if not hit or hit[0] != st.st_mtime_ns or hit[1] != st.st_size:
                c = json.loads(f.read_text(encoding="utf-8"))
                hit = _LIST_CACHE[f.name] = (st.st_mtime_ns, st.st_size, {
                    "id": c["id"],
                    "title": c.get("title", "Ny opgave"),
                    "cwd": c.get("cwd", str(HOME / "projects")),
                    "provider": c.get("provider", "claude-primary"),
                    "model": c.get("model", ""),
                    "effort": c.get("effort", "medium"),
                    "mode": c.get("mode", "auto"),
                    "surface": c.get("surface", "agent"),
                    "project_id": c.get("project_id", ""),
                    "message_count": len(c.get("messages", [])),
                    "updated_at": c.get("updated_at", c.get("created_at", 0)),
                    "sync_hidden": bool(c.get("sync_hidden")),
                })
        except Exception:
            continue
        if hit[2]["sync_hidden"]:
            continue
        items.append({**hit[2], "running": (hit[2]["id"] in _RUNNING_PROCS) or (hit[2]["id"] in _ACTIVE_RUNS)})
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
) -> dict[str, Any]:
    now = int(time.time())
    cid = secrets.token_hex(6)
    target_cwd = cwd if (cwd and Path(cwd).is_dir()) else str(HOME / "projects")
    chat = {
        "id": cid,
        "title": (title or "").strip() or "Ny opgave",
        "cwd": target_cwd,
        "provider": provider,
        "model": model or "",
        "effort": effort or "medium",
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
) -> dict[str, Any]:
    chat = load_chat(chat_id)
    if not chat:
        raise ValueError("Chat findes ikke")
    if title is not None and title.strip():
        chat["title"] = title.strip()
        chat["custom_title"] = True
    if cwd is not None and Path(cwd).is_dir():
        chat["cwd"] = cwd
    if provider is not None:
        chat["provider"] = provider
    if model is not None:
        chat["model"] = model
    if effort is not None:
        chat["effort"] = effort
    if mode is not None and mode in ("auto", "accept-edits", "plan", "manual"):
        chat["mode"] = mode
    if surface in ("agent", "chat"):
        chat["surface"] = surface
    if project_id is not None:
        if project_id != (chat.get("project_id") or ""):
            chat["project_manual"] = True
        chat["project_id"] = project_id
    chat["updated_at"] = int(time.time())
    _save_chat(chat)
    return chat


def delete_chat(chat_id: str) -> bool:
    p = _chat_path(chat_id)
    if p.exists():
        from app import sources
        from app.history_manager import _chat_owned_uids

        try:
            sources.hide("uids", list(_chat_owned_uids(json.loads(p.read_text(encoding="utf-8")))))
        except Exception:
            pass
        p.unlink()
        return True
    return False


def export_chat_markdown(chat_id: str) -> tuple[str, str]:
    chat = load_chat(chat_id)
    if not chat:
        raise ValueError("Chat findes ikke")
    title = chat.get("title") or "AI-CLI-Hub-Chat"
    safe = re.sub(r"[^a-zA-Z0-9æøåÆØÅ._-]+", "-", title).strip("-")[:60] or "chat"
    lines = [
        f"# {title}",
        "",
        f"- **Projektmappe:** `{chat.get('cwd', '')}`",
        f"- **Antal beskeder:** {len(chat.get('messages', []))}",
        "",
        "---",
        "",
    ]
    for m in chat.get("messages", []):
        who = "Bruger" if m.get("role") == "user" else f"Assistent ({m.get('provider', '')} · {m.get('model', '')})"
        lines.append(f"## {who}\n\n{m.get('content', '')}\n\n---\n")
    return f"{safe}.md", "\n".join(lines)


def cancel_chat(chat_id: str) -> bool:
    stopped = False
    proc = _RUNNING_PROCS.get(chat_id)
    if proc and proc.returncode is None:
        try:
            proc.terminate()
            stopped = True
        except Exception:
            pass
    task = _RUN_TASKS.get(chat_id)
    if task and not task.done():
        task.cancel()
        stopped = True
    return stopped


IMAGE_EXT_RE = re.compile(r"\.(png|jpe?g|webp|gif|bmp|svg)$", re.I)


def save_upload(chat_id: str, filename: str, content: bytes) -> dict[str, Any]:
    _chat_path(chat_id)  # validér chat_id
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename).name)[:80] or "upload.bin"
    dest_dir = UPLOADS_DIR / chat_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved_name = f"{int(time.time())}_{secrets.token_hex(3)}_{safe_name}"
    dest = dest_dir / saved_name
    dest.write_bytes(content)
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


def _build_handover_context(chat: dict[str, Any], max_turns: int = 8) -> str:
    msgs = chat.get("messages", [])[-max_turns:]
    if not msgs:
        return ""
    lines = [
        "[KONTEKST FRA SAMME OPGAVE — du overtager fra en tidligere model i AI CLI Hub]",
        f"Projektmappe: {chat.get('cwd')}",
        "",
    ]
    for m in msgs:
        role = "Bruger" if m["role"] == "user" else f"Assistent ({m.get('provider')}/{m.get('model') or 'default'})"
        text = (m.get("content") or "").strip()
        if len(text) > 1600:
            text = text[:1600] + "\n...[forkortet]"
        lines.append(f"### {role}:\n{text}\n")
    lines.append("[SLUT PÅ TIDLIGERE KONTEKST — fortsæt opgaven direkte ud fra brugerens nye besked nedenfor]\n")
    return "\n".join(lines)


def _compose_final_prompt(
    chat: dict[str, Any],
    user_text: str,
    applied_skills: list[dict[str, Any]],
    attachments: list[dict[str, Any]],
    switched_provider: bool,
) -> str:
    parts: list[str] = []
    if switched_provider:
        handover = _build_handover_context(chat)
        if handover:
            parts.append(handover)
    if applied_skills:
        skill_lines = ["[AKTIVE SKILLS FOR DENNE BESKED]"]
        for s in applied_skills:
            skill_lines.append(f"- **{s['name']} (`/{s['slug']}`)**: {s['prompt']}")
        parts.append("\n".join(skill_lines))
    if attachments:
        att_lines = ["[VEDHÆFTEDE FILER / BILLEDER — læs dem direkte hvis relevant]"]
        for a in attachments:
            att_lines.append(f"- {a.get('name')}: {a.get('path')}")
        parts.append("\n".join(att_lines))
    parts.append(user_text)
    return "\n\n".join(parts)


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
) -> AsyncGenerator[str, None]:
    """Kører én tur mod valgt CLI+model+mode, streamer SSE-events og gemmer historik + resume-ID."""
    chat = load_chat(chat_id)
    if not chat:
        yield f"data: {json.dumps({'type': 'error', 'message': 'Chat findes ikke'})}\n\n"
        return

    if chat_id in _RUNNING_PROCS:
        yield f"data: {json.dumps({'type': 'error', 'message': 'Der kører allerede et svar i denne chat'})}\n\n"
        return

    active_provider = provider or chat.get("provider", "claude-primary")
    active_model = model if model is not None else chat.get("model", "")
    active_effort = effort or chat.get("effort", "medium")
    active_mode = mode or chat.get("mode", "auto")
    active_surface = surface if surface in ("agent", "chat") else chat.get("surface", "agent")
    is_chat = active_surface == "chat"
    # Chat og agent har hver deres samtale hos udbyderen, så agentens adgang aldrig følger med over i chatten.
    sessions_key = "chat_sessions" if is_chat else "provider_sessions"
    active_cwd = cwd if (cwd and Path(cwd).is_dir()) else chat.get("cwd", str(HOME / "projects"))

    # Smart Auto-Router: vælger bedste udbyder & model ud fra opgavetype og live kvote!
    routed_note = ""
    if active_provider == "auto":
        from app.usage_manager import get_usage_overview
        try:
            u = await get_usage_overview(force_refresh=False)
            subs = {s["chat_provider"]: s for s in u.get("subscriptions", []) if s.get("status") == "ok" and s.get("windows")}
        except Exception:
            subs = {}
        def _free(pid: str) -> float:
            s = subs.get(pid)
            if not s:
                return -1.0
            return 100.0 - max(w["used_percent"] for w in s["windows"])

        is_heavy = (active_model == "best") or len(raw_prompt) > 280 or any(k in raw_prompt.lower() for k in ("arkitektur", "refactor", "debug", "fejl", "byg", "implement"))
        if active_model == "fast" or not is_heavy:
            # Hurtig opgave: vælg den med mest fri kvote
            ranked = sorted([("codex", "gpt-6.3-astra", "medium"), ("agy", "gemini-4-carbon", "medium"), ("claude-primary", "claude-haiku-4-5", "medium")], key=lambda x: _free(x[0]), reverse=True)
            active_provider, active_model, active_effort = ranked[0]
        else:
            ranked = sorted([("claude-primary", "claude-opus-5-6", "high"), ("codex", "gpt-6.3-astra", "high"), ("agy", "gemini-4-neon", "high")], key=lambda x: _free(x[0]), reverse=True)
            active_provider, active_model, active_effort = ranked[0]
        routed_note = f"Auto-Router valgte {active_provider} / {active_model}"

    agy_cli_model: str | None = None
    agy_cli_effort: str | None = None
    if active_provider == "agy":
        active_model, active_effort, agy_cli_model, agy_cli_effort = _resolve_agy_cli_target(active_model, active_effort)

    # Indsæt evt. projekt-instruktioner hvis chatten hører til et projekt
    proj_instr = ""
    if chat.get("project_id"):
        for p in list_chat_projects():
            if p["id"] == chat["project_id"] and p.get("instructions"):
                proj_instr = f"[PROJEKT-INSTRUKS ({p['name']})]\n{p['instructions']}"
                break

    cleaned_text, applied_skills = resolve_skills_for_prompt(raw_prompt, skill_ids)
    atts = attachments or []

    # Opdatér titel automatisk fra første brugerbesked
    if not chat["messages"] and chat.get("title") in ("", "Ny opgave"):
        short = cleaned_text.splitlines()[0][:56].strip()
        chat["title"] = short or "Ny opgave"

    # Afgør om vi skiftede udbyder siden sidst (så sender vi handover-kontekst med!)
    prev_provider = chat.get("last_provider")
    existing_session_id = chat.get(sessions_key, {}).get(active_provider)
    switched_surface = chat.get("last_surface", "agent") != active_surface
    switched_provider = bool(chat["messages"]) and (prev_provider != active_provider or switched_surface or not existing_session_id)

    final_prompt = _compose_final_prompt(chat, cleaned_text, applied_skills, atts, switched_provider)
    if proj_instr:
        final_prompt = proj_instr + "\n\n" + final_prompt

    # Gem brugerbesked straks
    now = int(time.time())
    user_msg = {
        "id": secrets.token_hex(4),
        "role": "user",
        "content": raw_prompt.strip(),
        "skills": [{"id": s["id"], "slug": s["slug"], "name": s["name"]} for s in applied_skills],
        "attachments": atts,
        "provider": active_provider,
        "model": active_model,
        "effort": active_effort,
        "mode": active_mode,
        "surface": active_surface,
        "created_at": now,
    }
    chat["messages"].append(user_msg)
    chat["provider"] = active_provider
    chat["model"] = active_model
    chat["effort"] = active_effort
    chat["mode"] = active_mode
    chat["surface"] = active_surface
    chat["cwd"] = active_cwd
    chat["updated_at"] = now
    _save_chat(chat)

    yield f"data: {json.dumps({'type': 'start', 'provider': active_provider, 'model': active_model, 'effort': active_effort, 'mode': active_mode, 'surface': active_surface, 'switched_provider': switched_provider, 'skills': user_msg['skills']})}\n\n"

    # Byg kommando + miljø for den valgte CLI og arbejdstilstand (auto / accept-edits / plan / manual)
    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    cmd: list[str] = []

    if active_provider in ("claude-primary", "claude-secondary"):
        for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            env.pop(k, None)
        if active_provider == "claude-secondary":
            env["CLAUDE_CONFIG_DIR"] = str(HOME / ".claude-secondary")
        else:
            env.pop("CLAUDE_CONFIG_DIR", None)
        cmd = [] if is_chat else [
            _find_bin("claude"),
            "-p",
            final_prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
        ]
        if is_chat:
            pass
        elif active_mode == "auto":
            cmd.append("--dangerously-skip-permissions")
        elif active_mode == "accept-edits":
            cmd.extend(["--permission-mode", "acceptEdits"])
        elif active_mode == "plan":
            cmd.extend(["--permission-mode", "plan"])
        else:
            cmd.extend(["--permission-mode", "default"])
        if existing_session_id and not switched_provider:
            cmd.extend(["--resume", existing_session_id])
        if active_model:
            cmd.extend(["--model", active_model])
        if active_effort:
            cmd.extend(["--effort", active_effort])

    elif active_provider in ("codex", "codex-2"):
        if active_provider == "codex-2":
            env["CODEX_HOME"] = str(HOME / ".codex-secondary")
        else:
            env.pop("CODEX_HOME", None)
        codex_bin = _find_bin("codex")
        mode_flags = (
            ["--dangerously-bypass-approvals-and-sandbox"]
            if active_mode == "auto"
            else (["-s", "read-only"] if active_mode == "plan" else ["-s", "workspace-write"])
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
        if active_model:
            cmd.extend(["-m", active_model])
        if active_effort:
            cmd.extend(["-c", f"model_reasoning_effort={active_effort}"])
        for a in atts:
            if re.search(r"\.(png|jpe?g|webp|gif)$", a.get("name", ""), re.I):
                cmd.extend(["-i", a["path"]])
        cmd.append(final_prompt)

    elif active_provider == "agy":
        cmd = [
            _find_bin("agy"),
            "-p",
            final_prompt,
            "--output-format",
            "stream-json",
        ]
        if active_mode == "plan":
            cmd.extend(["--mode", "plan"])
        elif active_mode == "auto":
            cmd.append("--dangerously-skip-permissions")
        else:
            cmd.extend(["--mode", "accept-edits"])
        if existing_session_id and not switched_provider:
            cmd.extend(["--conversation", existing_session_id])
        if agy_cli_model:
            cmd.extend(["--model", agy_cli_model])
        if agy_cli_effort:
            cmd.extend(["--effort", agy_cli_effort])
    else:
        yield f"data: {json.dumps({'type': 'error', 'message': f'Ukendt udbyder: {active_provider}'})}\n\n"
        return

    if is_chat:
        # Erstatter agent-kommandoen helt. Miljøet (konto) er sat ovenfor.
        from app.chat_mode import build_command

        run_cwd = str(UPLOADS_DIR / chat_id)
        try:
            cmd = build_command(
                active_provider,
                _find_bin({"claude": "claude", "codex": "codex", "agy": "agy"}[active_provider.split("-", 1)[0]]),
                env,
                final_prompt,
                Path(run_cwd),
                existing_session_id if not switched_provider else None,
                agy_cli_model if active_provider == "agy" else active_model,
                agy_cli_effort if active_provider == "agy" else active_effort,
                atts,
            )
        except (OSError, ValueError, KeyError) as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': f'Chat kunne ikke startes: {exc}'})}\n\n"
            return
    else:
        run_cwd = active_cwd

    t0 = time.time()
    used_model = agy_cli_model or active_model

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
    }
    _ACTIVE_RUNS[chat_id] = run_state

    sub_q: asyncio.Queue[str | None] = asyncio.Queue()
    _RUN_SUBSCRIBERS.setdefault(chat_id, []).append(sub_q)

    def _broadcast(ev_dict: dict[str, Any]) -> None:
        payload_str = f"data: {json.dumps(ev_dict)}\n\n"
        for q in list(_RUN_SUBSCRIBERS.get(chat_id, [])):
            q.put_nowait(payload_str)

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
        _broadcast({"type": "phases", "phases": run_state["phases"], "step": step, "status": run_state["status"]})
        return step

    def _persist_session_id(sid: str | None) -> None:
        if not sid:
            return
        # Husk alle sessioner, også dem der erstattes ved skift, så synk ikke henter dem ind som nye samtaler.
        uid = f"{active_provider}:{sid}"
        if uid not in chat.setdefault("owned_uids", []):
            chat["owned_uids"].append(uid)
        ps = chat.setdefault(sessions_key, {})
        if ps.get(active_provider) != sid:
            ps[active_provider] = sid
            _save_chat(chat)

    async def _execute_turn_bg() -> None:
        nonlocal used_model
        full_text = ""
        tools_log: list[dict[str, Any]] = []
        thinking_parts: list[str] = []
        new_session_id = existing_session_id
        usage_info: dict[str, Any] = {}
        stderr_lines: list[str] = []
        proc: asyncio.subprocess.Process | None = None

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=run_cwd,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=4 * 1024 * 1024,
            )
            _RUNNING_PROCS[chat_id] = proc

            async def _read_stderr() -> None:
                assert proc is not None and proc.stderr is not None
                while True:
                    line = await proc.stderr.readline()
                    if not line:
                        break
                    stderr_lines.append(line.decode("utf-8", errors="replace"))

            stderr_task = asyncio.create_task(_read_stderr())
            assert proc.stdout is not None

            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue

                # --- CLAUDE STREAM-JSON PARSER ---
                if active_provider in ("claude-primary", "claude-secondary"):
                    etype = ev.get("type")
                    if etype == "system" and ev.get("subtype") == "init":
                        new_session_id = ev.get("session_id") or new_session_id
                        _persist_session_id(new_session_id)
                        used_model = ev.get("model") or used_model
                        _broadcast({"type": "meta", "model": used_model, "session_id": new_session_id})
                    elif etype == "stream_event":
                        inner = ev.get("event") or {}
                        delta = inner.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            chunk = delta["text"]
                            if not full_text:
                                _push_run_task("Skriver svar til dig", "Skriver svar...", icon="✍️", name="Svar")
                            full_text += chunk
                            run_state["partial_text"] = full_text[-12000:]
                            _broadcast({"type": "delta", "text": chunk})
                        elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                            tchunk = delta["thinking"]
                            thinking_parts.append(tchunk)
                            run_state["thinking"] = "".join(thinking_parts)[-4000:]
                            run_state["status"] = "Tænker..."
                            _broadcast({"type": "thinking", "text": tchunk})
                    elif etype == "assistant":
                        msg = ev.get("message") or {}
                        used_model = msg.get("model") or used_model
                        for blk in msg.get("content") or []:
                            btype = blk.get("type")
                            if btype == "tool_use":
                                tname = str(blk.get("name", "tool"))
                                tinp = str(blk.get("input", ""))[:300]
                                titem = {"name": tname, "input": tinp}
                                tools_log.append(titem)
                                icon, cat_label, st_txt = _classify_tool_step(tname, tinp)
                                _push_run_task(cat_label, st_txt, icon=icon, name=tname, detail=tinp[:140])
                                _broadcast({"type": "tool", "tool": titem})
                            elif btype == "text" and blk.get("text") and not full_text:
                                full_text = blk["text"]
                                run_state["partial_text"] = full_text[-12000:]
                                _broadcast({"type": "delta", "text": full_text})
                    elif etype == "result":
                        new_session_id = ev.get("session_id") or new_session_id
                        if ev.get("result") and not full_text:
                            full_text = ev["result"]
                            run_state["partial_text"] = full_text[-12000:]
                            _broadcast({"type": "delta", "text": full_text})
                        usage_info = ev.get("usage") or {}
                        if ev.get("total_cost_usd") is not None:
                            usage_info["cost_usd"] = round(float(ev["total_cost_usd"]), 4)

                # --- CODEX EXEC --JSON PARSER ---
                elif active_provider in ("codex", "codex-2"):
                    etype = ev.get("type")
                    if etype == "thread.started":
                        new_session_id = ev.get("thread_id") or new_session_id
                        _persist_session_id(new_session_id)
                        _broadcast({"type": "meta", "model": used_model, "session_id": new_session_id})
                    elif etype in ("item.completed", "item.started"):
                        item = ev.get("item") or {}
                        itype = str(item.get("type") or "")
                        if itype == "agent_message" and item.get("text"):
                            if not full_text:
                                _push_run_task("Skriver svar til dig", "Skriver svar...", icon="✍️", name="Svar")
                            chunk = item["text"]
                            if full_text and not full_text.endswith("\n"):
                                chunk = "\n\n" + chunk
                            full_text += chunk
                            run_state["partial_text"] = full_text[-12000:]
                            _broadcast({"type": "delta", "text": chunk})
                        elif itype == "reasoning" and item.get("text"):
                            rtxt = str(item["text"])
                            thinking_parts.append(rtxt + "\n")
                            run_state["thinking"] = "".join(thinking_parts)[-4000:]
                            run_state["status"] = "Tænker..."
                            _broadcast({"type": "thinking", "text": rtxt + "\n"})
                        elif etype == "item.started" and itype in ("command_execution", "mcp_tool_call", "file_change", "web_search"):
                            detail = str(item.get("command") or item.get("tool") or item.get("path") or item.get("query") or "")[:300]
                            titem = {"name": itype, "input": detail}
                            tools_log.append(titem)
                            icon, cat_label, st_txt = _classify_tool_step(itype, detail)
                            _push_run_task(cat_label, st_txt, icon=icon, name=itype, detail=detail[:140])
                            _broadcast({"type": "tool", "tool": titem})
                        elif etype == "item.completed" and itype in ("command_execution", "mcp_tool_call", "file_change", "web_search"):
                            _finish_open_steps()
                    elif etype == "turn.completed":
                        usage_info = ev.get("usage") or {}

                # --- ANTIGRAVITY (AGY) STREAM-JSON PARSER ---
                elif active_provider == "agy":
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
                            chunk = su["text_delta"]
                            if not full_text:
                                _push_run_task("Skriver svar til dig", "Skriver svar...", icon="✍️", name="Svar")
                            full_text += chunk
                            run_state["partial_text"] = full_text[-12000:]
                            _broadcast({"type": "delta", "text": chunk})
                        elif stype in ("thought", "thinking") and su.get("text_delta"):
                            tchunk = su["text_delta"]
                            thinking_parts.append(tchunk)
                            run_state["thinking"] = "".join(thinking_parts)[-4000:]
                            run_state["status"] = "Tænker..."
                            _broadcast({"type": "thinking", "text": tchunk})
                        elif stype not in ("user_input", "agent_response", "thought", "thinking", ""):
                            detail = str(su.get("title") or su.get("tool_name") or su.get("summary") or "")[:300]
                            if sstate == "ACTIVE":
                                titem = {"name": stype, "input": detail}
                                tools_log.append(titem)
                                icon, cat_label, st_txt = _classify_tool_step(stype, detail)
                                _push_run_task(detail or cat_label, st_txt, icon=icon, name=stype, detail=detail[:140])
                                _broadcast({"type": "tool", "tool": titem})
                            elif sstate in ("DONE", "COMPLETED", "ERROR", "FAILED"):
                                _finish_open_steps()
                    elif ename == "result":
                        res = ev.get("result") or {}
                        new_session_id = res.get("conversation_id") or new_session_id
                        if res.get("response") and not full_text:
                            full_text = res["response"]
                            run_state["partial_text"] = full_text[-12000:]
                            _broadcast({"type": "delta", "text": full_text})
                        usage_info = res.get("usage") or {}

            await proc.wait()
            await stderr_task
            rc = proc.returncode or 0

            if not full_text and rc != 0:
                err_txt = "".join(stderr_lines)[-1500:].strip() or f"CLI afsluttede med kode {rc}"
                full_text = f"⚠️ Fejl fra {active_provider}:\n```\n{err_txt}\n```"
                _broadcast({"type": "delta", "text": full_text})

            if is_chat and not full_text and rc == 0:
                full_text = "Der kom intet svar. Skulle der bruges en fil eller et system, så skift til Agent under skrivefeltet."
                _broadcast({"type": "delta", "text": full_text})

            _finish_open_steps(close_phases=True)
            duration_ms = int((time.time() - t0) * 1000)
            asst_msg = {
                "id": secrets.token_hex(4),
                "role": "assistant",
                "content": full_text.strip(),
                "provider": active_provider,
                "model": used_model,
                "effort": active_effort,
                "surface": active_surface,
                "tools": tools_log,
                "steps": run_state["tasks"],
                "phases": run_state["phases"],
                "thinking": "".join(thinking_parts).strip()[:4000],
                "duration_ms": duration_ms,
                "usage": usage_info,
                "created_at": int(time.time()),
            }
            chat["messages"].append(asst_msg)
            chat["last_provider"] = active_provider
            chat["last_surface"] = active_surface
            if new_session_id:
                chat.setdefault(sessions_key, {})[active_provider] = new_session_id
            chat["updated_at"] = int(time.time())
            _save_chat(chat)

            _broadcast({"type": "done", "message": asst_msg, "title": chat["title"]})
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            raise
        except Exception as exc:
            _broadcast({"type": "error", "message": str(exc)})
        finally:
            _RUNNING_PROCS.pop(chat_id, None)
            _ACTIVE_RUNS.pop(chat_id, None)
            _RUN_TASKS.pop(chat_id, None)
            for q in list(_RUN_SUBSCRIBERS.pop(chat_id, [])):
                q.put_nowait(None)

    _RUN_TASKS[chat_id] = asyncio.create_task(_execute_turn_bg())

    try:
        while True:
            chunk = await sub_q.get()
            if chunk is None:
                break
            yield chunk
    except asyncio.CancelledError:
        # Browseren lukkede eller trykkede F5 — lad baggrundsopgaven fortsætte uforstyrret!
        return
    finally:
        subs = _RUN_SUBSCRIBERS.get(chat_id)
        if subs and sub_q in subs:
            subs.remove(sub_q)


async def stream_team_turn(
    chat_id: str,
    task_prompt: str,
    agents: list[dict[str, Any]],
    strategy: str = "pipeline",
    cwd: str | None = None,
) -> AsyncGenerator[str, None]:
    """Kører 2-3 agenter i samme opgave (pipeline eller parallelt) og samler alt i chatten."""
    chat = load_chat(chat_id)
    if not chat:
        yield f"data: {json.dumps({'type': 'error', 'message': 'Chat findes ikke'})}\n\n"
        return

    active_cwd = cwd if (cwd and Path(cwd).is_dir()) else chat.get("cwd", str(HOME / "projects"))
    if not chat["messages"] and chat.get("title") in ("", "Ny opgave"):
        chat["title"] = f"👥 {task_prompt.splitlines()[0][:48].strip()}"

    # Gem brugerens samlede team-opgave
    chat["messages"].append({
        "id": secrets.token_hex(4),
        "role": "user",
        "content": f"[👥 Multi-Agent Team ({'Stafet' if strategy == 'pipeline' else 'Parallelt'})]\n{task_prompt.strip()}",
        "provider": "team",
        "model": f"{len(agents)} agenter",
        "created_at": int(time.time()),
    })
    _save_chat(chat)

    yield f"data: {json.dumps({'type': 'team_start', 'strategy': strategy, 'agents': agents})}\n\n"

    async def _run_agent_single(idx: int, ag: dict[str, Any], prompt_text: str) -> dict[str, Any]:
        tmp_chat = create_chat(
            title=f"Team-{ag.get('role', idx)}",
            cwd=active_cwd,
            provider=ag.get("provider", "claude-primary"),
            model=ag.get("model", ""),
            mode=ag.get("mode", "auto"),
        )
        final_msg: dict[str, Any] | None = None
        try:
            async for chunk in stream_chat_turn(
                tmp_chat["id"],
                prompt_text,
                provider=ag.get("provider"),
                model=ag.get("model") or None,
                mode=ag.get("mode", "auto"),
                cwd=active_cwd,
            ):
                if '"type": "done"' in chunk:
                    ev = json.loads(chunk.strip()[5:].strip())
                    final_msg = ev.get("message")
        finally:
            delete_chat(tmp_chat["id"])
        return final_msg or {
            "id": secrets.token_hex(4),
            "role": "assistant",
            "content": "(Intet svar fra agent)",
            "provider": ag.get("provider", ""),
            "model": ag.get("model", ""),
            "created_at": int(time.time()),
        }

    if strategy == "parallel":
        queue: asyncio.Queue[tuple[int, str, Any]] = asyncio.Queue()

        async def _worker(idx: int, ag: dict[str, Any]) -> None:
            role = ag.get("role") or f"Agent {idx + 1}"
            p = (
                f"[DU ER AGENT '{role}' I ET MULTI-AGENT TEAM]\n"
                f"Projektmappe: {active_cwd}\n"
                f"Din specifikke rolle: {ag.get('instructions') or role}\n\n"
                f"Fælles opgave:\n{task_prompt}"
            )
            await queue.put((idx, "running", role))
            msg = await _run_agent_single(idx, ag, p)
            msg["agent_role"] = role
            msg["content"] = f"### 👥 {role} ({msg.get('provider')}/{msg.get('model') or 'default'})\n\n{msg.get('content', '')}"
            await queue.put((idx, "done", msg))

        tasks = [asyncio.create_task(_worker(i, ag)) for i, ag in enumerate(agents)]
        done_count = 0
        collected: list[dict[str, Any]] = []
        while done_count < len(agents):
            idx, st, payload = await queue.get()
            if st == "running":
                yield f"data: {json.dumps({'type': 'agent_status', 'index': idx, 'status': 'running', 'role': payload})}\n\n"
            elif st == "done":
                done_count += 1
                collected.append(payload)
                c_now = load_chat(chat_id)
                if c_now:
                    c_now["messages"].append(payload)
                    c_now["updated_at"] = int(time.time())
                    _save_chat(c_now)
                yield f"data: {json.dumps({'type': 'agent_done', 'index': idx, 'message': payload})}\n\n"
        await asyncio.gather(*tasks, return_exceptions=True)
    else:
        # Pipeline (stafet): hver agent bygger videre på forrige agents resultat
        prior_summary = ""
        for idx, ag in enumerate(agents):
            role = ag.get("role") or f"Agent {idx + 1}"
            yield f"data: {json.dumps({'type': 'agent_status', 'index': idx, 'status': 'running', 'role': role})}\n\n"
            p = (
                f"[DU ER TRIN {idx + 1}/{len(agents)}: '{role}' I ET MULTI-AGENT TEAM]\n"
                f"Projektmappe: {active_cwd}\n"
                f"Din rolle: {ag.get('instructions') or role}\n\n"
                f"Hovedopgave:\n{task_prompt}\n"
            )
            if prior_summary:
                p += f"\n[RESULTAT FRA FORRIGE AGENT(ER)]:\n{prior_summary[-4500:]}\n"
            msg = await _run_agent_single(idx, ag, p)
            msg["agent_role"] = role
            raw_txt = msg.get("content", "")
            prior_summary += f"\n--- {role} ---\n{raw_txt[:2200]}\n"
            msg["content"] = f"### 👥 Trin {idx + 1}: {role} ({msg.get('provider')}/{msg.get('model') or 'default'})\n\n{raw_txt}"
            c_now = load_chat(chat_id)
            if c_now:
                c_now["messages"].append(msg)
                c_now["updated_at"] = int(time.time())
                _save_chat(c_now)
            yield f"data: {json.dumps({'type': 'agent_done', 'index': idx, 'message': msg})}\n\n"

    yield f"data: {json.dumps({'type': 'team_done'})}\n\n"
