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
LOCAL_BIN = HOME / ".local" / "bin"

_MODELS_CACHE: tuple[float, dict[str, Any]] | None = None
_MODELS_TTL = 600
_RUNNING_PROCS: dict[str, asyncio.subprocess.Process] = {}


def _find_bin(name: str) -> str:
    cand = LOCAL_BIN / name
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return shutil.which(name) or name


def _discover_codex_models() -> list[dict[str, str]]:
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
    found: list[str] = []
    if cache_file.exists():
        try:
            text = cache_file.read_text(encoding="utf-8", errors="replace")
            raw = set(re.findall(r'"((?:gpt-|o[0-9]|codex-)[^"]+)"', text))
            found = sorted(
                [m for m in raw if len(m) < 40 and not m.endswith("-auto-review") and m != "gpt-reserve"],
                reverse=True,
            )
        except Exception:
            pass
    if configured_default:
        found = [configured_default] + [m for m in found if m != configured_default]
    if not found:
        found = ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol"]
    return [{"id": m, "label": m} for m in found]


def _discover_agy_models() -> list[dict[str, str]]:
    agy_bin = _find_bin("agy")
    models: list[dict[str, str]] = []
    try:
        proc = subprocess.run([agy_bin, "models"], capture_output=True, text=True, timeout=12)
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                line = line.strip()
                if not line or line.startswith("Fetching") or "\t" not in line:
                    continue
                mid, label = line.split("\t", 1)
                models.append({"id": mid.strip(), "label": label.strip()})
    except Exception:
        pass
    if not models:
        models = [
            {"id": "gemini-4-neon-medium", "label": "Gemini Neon (Medium)"},
            {"id": "gemini-4-neon-high", "label": "Gemini Neon (High)"},
            {"id": "gemini-4-carbon-medium", "label": "Gemini Carbon (Medium)"},
            {"id": "gemini-4-hydrogen-medium", "label": "Gemini Hydrogen (Medium)"},
            {"id": "claude-opus-5-5-medium", "label": "Claude Opus 5.5 (Medium)"},
            {"id": "claude-sonnet-5-5-medium", "label": "Claude Sonnet 5.5 (Medium)"},
        ]
    return models


def get_model_catalog(force_refresh: bool = False) -> dict[str, Any]:
    global _MODELS_CACHE
    now = time.time()
    if not force_refresh and _MODELS_CACHE and (now - _MODELS_CACHE[0] < _MODELS_TTL):
        return _MODELS_CACHE[1]

    claude_models = [
        {"id": "claude-opus-5-6", "label": "Claude Opus 5.6 (Stærkest)"},
        {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5 (Balanceret)"},
        {"id": "claude-haiku-4-5", "label": "Claude Haiku 4.5 (Hurtig)"},
        {"id": "opus", "label": "Claude Opus (auto-nyeste)"},
        {"id": "sonnet", "label": "Claude Sonnet (auto-nyeste)"},
        {"id": "haiku", "label": "Claude Haiku (auto-nyeste)"},
    ]
    codex_models = _discover_codex_models()
    agy_models = _discover_agy_models()

    catalog = {
        "providers": [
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
                "default_model": "gemini-4-neon-medium",
                "efforts": ["low", "medium", "high", "xhigh", "max"],
                "default_effort": "medium",
                "models": agy_models,
            },
        ]
    }
    _MODELS_CACHE = (now, catalog)
    return catalog


def _chat_path(chat_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{6,24}", chat_id):
        raise ValueError("Ugyldigt chat-ID")
    return CHATS_DIR / f"{chat_id}.json"


def _save_chat(chat: dict[str, Any]) -> None:
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    p = _chat_path(chat["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(chat, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def load_chat(chat_id: str) -> dict[str, Any] | None:
    p = _chat_path(chat_id)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def list_chats() -> list[dict[str, Any]]:
    CHATS_DIR.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    for f in CHATS_DIR.glob("*.json"):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            items.append({
                "id": c["id"],
                "title": c.get("title", "Ny opgave"),
                "cwd": c.get("cwd", str(HOME / "projects")),
                "provider": c.get("provider", "claude-primary"),
                "model": c.get("model", ""),
                "effort": c.get("effort", "medium"),
                "message_count": len(c.get("messages", [])),
                "updated_at": c.get("updated_at", c.get("created_at", 0)),
                "running": c["id"] in _RUNNING_PROCS,
            })
        except Exception:
            continue
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items


def create_chat(
    title: str | None = None,
    cwd: str | None = None,
    provider: str = "claude-primary",
    model: str | None = None,
    effort: str = "medium",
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
) -> dict[str, Any]:
    chat = load_chat(chat_id)
    if not chat:
        raise ValueError("Chat findes ikke")
    if title is not None and title.strip():
        chat["title"] = title.strip()
    if cwd is not None and Path(cwd).is_dir():
        chat["cwd"] = cwd
    if provider is not None:
        chat["provider"] = provider
    if model is not None:
        chat["model"] = model
    if effort is not None:
        chat["effort"] = effort
    chat["updated_at"] = int(time.time())
    _save_chat(chat)
    return chat


def delete_chat(chat_id: str) -> bool:
    p = _chat_path(chat_id)
    if p.exists():
        p.unlink()
        return True
    return False


def cancel_chat(chat_id: str) -> bool:
    proc = _RUNNING_PROCS.get(chat_id)
    if proc and proc.returncode is None:
        try:
            proc.terminate()
            return True
        except Exception:
            pass
    return False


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
    cwd: str | None = None,
    skill_ids: list[str] | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> AsyncGenerator[str, None]:
    """Kører én tur mod valgt CLI+model, streamer SSE-events og gemmer historik + resume-ID."""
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
    active_cwd = cwd if (cwd and Path(cwd).is_dir()) else chat.get("cwd", str(HOME / "projects"))

    cleaned_text, applied_skills = resolve_skills_for_prompt(raw_prompt, skill_ids)
    atts = attachments or []

    # Opdatér titel automatisk fra første brugerbesked
    if not chat["messages"] and chat.get("title") in ("", "Ny opgave"):
        short = cleaned_text.splitlines()[0][:56].strip()
        chat["title"] = short or "Ny opgave"

    # Afgør om vi skiftede udbyder siden sidst (så sender vi handover-kontekst med!)
    prev_provider = chat.get("last_provider")
    existing_session_id = chat.get("provider_sessions", {}).get(active_provider)
    switched_provider = bool(chat["messages"]) and (prev_provider != active_provider or not existing_session_id)

    final_prompt = _compose_final_prompt(chat, cleaned_text, applied_skills, atts, switched_provider)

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
        "created_at": now,
    }
    chat["messages"].append(user_msg)
    chat["provider"] = active_provider
    chat["model"] = active_model
    chat["effort"] = active_effort
    chat["cwd"] = active_cwd
    chat["updated_at"] = now
    _save_chat(chat)

    yield f"data: {json.dumps({'type': 'start', 'provider': active_provider, 'model': active_model, 'effort': active_effort, 'switched_provider': switched_provider, 'skills': user_msg['skills']})}\n\n"

    # Byg kommando + miljø for den valgte CLI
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
        cmd = [
            _find_bin("claude"),
            "-p",
            final_prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--dangerously-skip-permissions",
        ]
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
        if existing_session_id and not switched_provider:
            cmd = [
                codex_bin,
                "exec",
                "resume",
                existing_session_id,
                "--json",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
            ]
        else:
            cmd = [
                codex_bin,
                "exec",
                "--json",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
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
            "--no-server",
            "--mode",
            "auto",
            "--dangerously-skip-permissions",
        ]
        if existing_session_id and not switched_provider:
            cmd.extend(["--conversation", existing_session_id])
        if active_model:
            cmd.extend(["--model", active_model])
        if active_effort:
            cmd.extend(["--effort", active_effort])
    else:
        yield f"data: {json.dumps({'type': 'error', 'message': f'Ukendt udbyder: {active_provider}'})}\n\n"
        return

    t0 = time.time()
    full_text = ""
    tools_log: list[dict[str, Any]] = []
    thinking_parts: list[str] = []
    new_session_id = existing_session_id
    used_model = active_model
    usage_info: dict[str, Any] = {}
    stderr_lines: list[str] = []

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=active_cwd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        _RUNNING_PROCS[chat_id] = proc

        async def _read_stderr() -> None:
            assert proc.stderr is not None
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
                    used_model = ev.get("model") or used_model
                    yield f"data: {json.dumps({'type': 'meta', 'model': used_model, 'session_id': new_session_id})}\n\n"
                elif etype == "stream_event":
                    inner = ev.get("event") or {}
                    delta = inner.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        chunk = delta["text"]
                        full_text += chunk
                        yield f"data: {json.dumps({'type': 'delta', 'text': chunk})}\n\n"
                    elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                        thinking_parts.append(delta["thinking"])
                        yield f"data: {json.dumps({'type': 'thinking', 'text': delta['thinking']})}\n\n"
                elif etype == "assistant":
                    msg = ev.get("message") or {}
                    used_model = msg.get("model") or used_model
                    for blk in msg.get("content") or []:
                        btype = blk.get("type")
                        if btype == "tool_use":
                            titem = {"name": blk.get("name", "tool"), "input": str(blk.get("input", ""))[:300]}
                            tools_log.append(titem)
                            yield f"data: {json.dumps({'type': 'tool', 'tool': titem})}\n\n"
                        elif btype == "text" and blk.get("text") and not full_text:
                            full_text = blk["text"]
                            yield f"data: {json.dumps({'type': 'delta', 'text': full_text})}\n\n"
                elif etype == "result":
                    new_session_id = ev.get("session_id") or new_session_id
                    if ev.get("result") and not full_text:
                        full_text = ev["result"]
                        yield f"data: {json.dumps({'type': 'delta', 'text': full_text})}\n\n"
                    usage_info = ev.get("usage") or {}
                    if ev.get("total_cost_usd") is not None:
                        usage_info["cost_usd"] = round(float(ev["total_cost_usd"]), 4)

            # --- CODEX EXEC --JSON PARSER ---
            elif active_provider in ("codex", "codex-2"):
                etype = ev.get("type")
                if etype == "thread.started":
                    new_session_id = ev.get("thread_id") or new_session_id
                    yield f"data: {json.dumps({'type': 'meta', 'model': used_model, 'session_id': new_session_id})}\n\n"
                elif etype in ("item.completed", "item.started"):
                    item = ev.get("item") or {}
                    itype = item.get("type")
                    if itype == "agent_message" and item.get("text"):
                        chunk = item["text"]
                        if full_text and not full_text.endswith("\n"):
                            chunk = "\n\n" + chunk
                        full_text += chunk
                        yield f"data: {json.dumps({'type': 'delta', 'text': chunk})}\n\n"
                    elif itype == "reasoning" and item.get("text"):
                        thinking_parts.append(item["text"])
                        yield f"data: {json.dumps({'type': 'thinking', 'text': item['text'] + '\n'})}\n\n"
                    elif etype == "item.started" and itype in ("command_execution", "mcp_tool_call", "file_change"):
                        titem = {
                            "name": itype,
                            "input": str(item.get("command") or item.get("tool") or item.get("path") or "")[:300],
                        }
                        tools_log.append(titem)
                        yield f"data: {json.dumps({'type': 'tool', 'tool': titem})}\n\n"
                elif etype == "turn.completed":
                    usage_info = ev.get("usage") or {}

            # --- ANTIGRAVITY (AGY) STREAM-JSON PARSER ---
            elif active_provider == "agy":
                ename = ev.get("event")
                if ename == "init":
                    new_session_id = ev.get("conversation_id") or new_session_id
                    yield f"data: {json.dumps({'type': 'meta', 'model': used_model, 'session_id': new_session_id})}\n\n"
                elif ename == "step_update":
                    su = ev.get("step_update") or {}
                    stype = su.get("step_type", "")
                    if stype == "agent_response" and su.get("text_delta"):
                        chunk = su["text_delta"]
                        full_text += chunk
                        yield f"data: {json.dumps({'type': 'delta', 'text': chunk})}\n\n"
                    elif stype in ("thought", "thinking") and su.get("text_delta"):
                        thinking_parts.append(su["text_delta"])
                        yield f"data: {json.dumps({'type': 'thinking', 'text': su['text_delta']})}\n\n"
                    elif stype not in ("user_input", "agent_response", "thought", "thinking", "") and su.get("state") == "ACTIVE":
                        titem = {"name": stype, "input": str(su.get("title") or su.get("tool_name") or "")[:300]}
                        tools_log.append(titem)
                        yield f"data: {json.dumps({'type': 'tool', 'tool': titem})}\n\n"
                elif ename == "result":
                    res = ev.get("result") or {}
                    new_session_id = res.get("conversation_id") or new_session_id
                    if res.get("response") and not full_text:
                        full_text = res["response"]
                        yield f"data: {json.dumps({'type': 'delta', 'text': full_text})}\n\n"
                    usage_info = res.get("usage") or {}

        await proc.wait()
        await stderr_task
        rc = proc.returncode or 0

        if not full_text and rc != 0:
            err_txt = "".join(stderr_lines)[-1500:].strip() or f"CLI afsluttede med kode {rc}"
            full_text = f"⚠️ Fejl fra {active_provider}:\n```\n{err_txt}\n```"
            yield f"data: {json.dumps({'type': 'delta', 'text': full_text})}\n\n"

        duration_ms = int((time.time() - t0) * 1000)
        asst_msg = {
            "id": secrets.token_hex(4),
            "role": "assistant",
            "content": full_text.strip(),
            "provider": active_provider,
            "model": used_model,
            "effort": active_effort,
            "tools": tools_log,
            "thinking": "".join(thinking_parts).strip()[:4000],
            "duration_ms": duration_ms,
            "usage": usage_info,
            "created_at": int(time.time()),
        }
        chat["messages"].append(asst_msg)
        chat["last_provider"] = active_provider
        if new_session_id:
            chat.setdefault("provider_sessions", {})[active_provider] = new_session_id
        chat["updated_at"] = int(time.time())
        _save_chat(chat)

        yield f"data: {json.dumps({'type': 'done', 'message': asst_msg, 'title': chat['title']})}\n\n"
    except asyncio.CancelledError:
        cancel_chat(chat_id)
        raise
    except Exception as exc:
        yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
    finally:
        _RUNNING_PROCS.pop(chat_id, None)
