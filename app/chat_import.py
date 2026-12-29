"""Samlet import og live-synkronisering af chats fra Claude, ChatGPT, Gemini og andre tjenester.

Understøtter både officielle dataeksporter (ZIP, JSON, HTML, Markdown, tekst), direkte indsat tekst
og løbende synkronisering fra hubbens browserudvidelse uden dubletter."""
from __future__ import annotations

import hashlib
import html as html_lib
import io
import json
import os
import re
import secrets
import time
import zipfile
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app import accounts, filer, plain_text, sources

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))

SOURCE_LABELS: dict[str, str] = {
    "claude-web": "Claude Chat",
    "chatgpt-web": "ChatGPT",
    "gemini-web": "Gemini Chat",
    "other-web": "Web Chat",
    "markdown": "Importeret chat",
}

SOURCE_COLORS: dict[str, str] = {
    "claude-web": "#d97757",
    "chatgpt-web": "#10a37f",
    "gemini-web": "#4285f4",
    "other-web": "#a78bfa",
    "markdown": "#94a3b8",
}


def _status_file() -> Path:
    base = Path(os.environ.get("AI_HUB_DATA_DIR", str(DATA_DIR)))
    return base / "import_status.json"


def _to_unix(value: Any, fallback: int) -> int:
    if isinstance(value, (int, float)):
        v = int(value)
        if v > 1_000_000_000_000:
            v //= 1000
        return v if v > 0 else fallback
    if isinstance(value, str) and value.strip():
        s = value.strip()
        if re.fullmatch(r"\d{10,13}(?:\.\d+)?", s):
            v = int(float(s))
            return v // 1000 if v > 1_000_000_000_000 else v
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            return fallback
    return fallback


def _short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _default_provider_for(source: str) -> str:
    if source == "chatgpt-web":
        ids = accounts.ids("codex")
        return ids[0] if ids else "codex"
    if source == "gemini-web":
        ids = accounts.ids("agy")
        return ids[0] if ids else "agy"
    ids = accounts.ids("claude")
    return ids[0] if ids else "claude-primary"


def _clean_blocks(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                if item.strip():
                    parts.append(item.strip())
            elif isinstance(item, dict):
                btype = str(item.get("type") or item.get("content_type") or "").lower()
                if btype in ("thinking", "thoughts", "reasoning_recap"):
                    continue
                if btype == "tool_use" and item.get("input") and isinstance(item["input"], dict):
                    # Claude Artifacts ligger ofte som tool_use med content/code
                    art_title = str(item["input"].get("title") or item.get("name") or "").strip()
                    art_body = str(item["input"].get("content") or item["input"].get("code") or "").strip()
                    lang = str(item["input"].get("language") or "").strip()
                    if art_body:
                        head = f"**{art_title}**\n" if art_title else ""
                        fence = f"```{lang}\n{art_body}\n```" if lang or "\n" in art_body else art_body
                        parts.append(f"{head}{fence}".strip())
                    continue
                if btype in ("code", "execution_output") and item.get("text"):
                    parts.append(f"```\n{str(item['text']).strip()}\n```")
                    continue
                txt = _clean_blocks(item.get("text") if "text" in item else item.get("content") if "content" in item else item.get("parts"))
                if txt:
                    parts.append(txt)
        return "\n\n".join(p for p in parts if p).strip()
    if isinstance(value, dict):
        if "parts" in value:
            return _clean_blocks(value["parts"])
        if "text" in value:
            return _clean_blocks(value["text"])
        if "content" in value:
            return _clean_blocks(value["content"])
        return ""
    return str(value).strip()


def _normalize_role(role: str) -> str | None:
    r = (role or "").strip().lower()
    if r in ("human", "user", "prompt", "me", "bruger", "du", "you"):
        return "user"
    if r in ("assistant", "assistent", "model", "ai", "bot", "claude", "chatgpt", "gpt", "gemini"):
        return "assistant"
    return None


def _parse_claude_conv(raw: dict[str, Any], now: int) -> dict[str, Any] | None:
    msgs_raw = raw.get("chat_messages")
    if not isinstance(msgs_raw, list):
        return None
    messages: list[dict[str, Any]] = []
    for m in msgs_raw:
        if not isinstance(m, dict):
            continue
        role = _normalize_role(str(m.get("sender") or m.get("role") or ""))
        if not role:
            continue
        text = _clean_blocks(m.get("content")) or _clean_blocks(m.get("text"))
        atts = m.get("attachments") or m.get("files") or []
        if isinstance(atts, list) and atts:
            att_parts: list[str] = []
            for a in atts:
                if not isinstance(a, dict):
                    continue
                fname = str(a.get("file_name") or a.get("name") or "fil").strip()
                extracted = str(a.get("extracted_content") or "").strip()
                if extracted and len(extracted) <= 12_000:
                    att_parts.append(f"**Vedhæftet: {fname}**\n```\n{extracted}\n```")
                elif fname:
                    att_parts.append(f"*[Vedhæftet fil: {fname}]*")
            if att_parts:
                text = "\n\n".join([p for p in (text, *att_parts) if p]).strip()
        if not text:
            continue
        ts = _to_unix(m.get("created_at") or m.get("updated_at"), now)
        messages.append({"role": role, "content": text, "created_at": ts, "model": str(raw.get("model") or "")})
    if not messages:
        return None
    ext_id = str(raw.get("uuid") or raw.get("id") or _short_hash(f"claude:{raw.get('name','')}:{messages[0]['content'][:100]}")).strip()
    title = str(raw.get("name") or raw.get("title") or messages[0]["content"].splitlines()[0][:70]).strip() or "Claude Chat"
    created = _to_unix(raw.get("created_at"), messages[0]["created_at"])
    updated = _to_unix(raw.get("updated_at"), messages[-1]["created_at"])
    url = str(raw.get("url") or (f"https://claude.ai/chat/{ext_id}" if re.fullmatch(r"[0-9a-fA-F-]{32,36}", ext_id) else ""))
    return {
        "source": "claude-web",
        "external_id": ext_id,
        "title": title[:120],
        "url": url,
        "model": str(raw.get("model") or ""),
        "created_at": created,
        "updated_at": max(created, updated),
        "messages": messages,
    }


def _parse_chatgpt_conv(raw: dict[str, Any], now: int) -> dict[str, Any] | None:
    mapping = raw.get("mapping")
    if not isinstance(mapping, dict) or not mapping:
        return None
    node_id = raw.get("current_node")
    chain: list[dict[str, Any]] = []
    visited: set[str] = set()
    if node_id and str(node_id) in mapping:
        cur: str | None = str(node_id)
        while cur and cur not in visited:
            visited.add(cur)
            node = mapping.get(cur)
            if not isinstance(node, dict):
                break
            chain.append(node)
            parent = node.get("parent")
            cur = str(parent) if parent else None
        chain.reverse()
    else:
        chain = [n for n in mapping.values() if isinstance(n, dict)]
        chain.sort(key=lambda n: float(((n.get("message") or {}).get("create_time")) or 0))

    default_model = str(raw.get("default_model_slug") or "")
    messages: list[dict[str, Any]] = []
    for node in chain:
        msg = node.get("message")
        if not isinstance(msg, dict):
            continue
        meta = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}
        if meta.get("is_visually_hidden_from_conversation"):
            continue
        author = msg.get("author") if isinstance(msg.get("author"), dict) else {}
        role = _normalize_role(str(author.get("role") or ""))
        if not role:
            continue
        content_obj = msg.get("content")
        if isinstance(content_obj, dict) and content_obj.get("content_type") in ("thoughts", "reasoning_recap", "model_editable_context"):
            continue
        text = _clean_blocks(content_obj)
        if not text:
            continue
        ts = _to_unix(msg.get("create_time") or msg.get("update_time"), now)
        model_slug = str(meta.get("model_slug") or default_model)
        if messages and messages[-1]["role"] == "assistant" and role == "assistant" and abs(ts - messages[-1]["created_at"]) <= 5:
            messages[-1]["content"] = f"{messages[-1]['content']}\n\n{text}".strip()
        else:
            messages.append({"role": role, "content": text, "created_at": ts, "model": model_slug if role == "assistant" else ""})
    if not messages:
        return None
    ext_id = str(raw.get("conversation_id") or raw.get("id") or _short_hash(f"gpt:{raw.get('title','')}:{messages[0]['content'][:100]}")).strip()
    title = str(raw.get("title") or messages[0]["content"].splitlines()[0][:70]).strip() or "ChatGPT"
    created = _to_unix(raw.get("create_time"), messages[0]["created_at"])
    updated = _to_unix(raw.get("update_time"), messages[-1]["created_at"])
    url = str(raw.get("url") or (f"https://chatgpt.com/c/{ext_id}" if re.fullmatch(r"[0-9a-fA-F-]{32,36}", ext_id) else ""))
    return {
        "source": "chatgpt-web",
        "external_id": ext_id,
        "title": title[:120],
        "url": url,
        "model": default_model,
        "created_at": created,
        "updated_at": max(created, updated),
        "messages": messages,
    }


def _parse_gemini_or_generic_conv(raw: dict[str, Any], now: int) -> dict[str, Any] | None:
    # Google AI Studio format: chunkedPrompt.chunks
    chunks = ((raw.get("chunkedPrompt") or {}).get("chunks")) if isinstance(raw.get("chunkedPrompt"), dict) else None
    msgs_raw = chunks if isinstance(chunks, list) else (raw.get("messages") or raw.get("turns") or raw.get("contents"))
    messages: list[dict[str, Any]] = []
    source = str(raw.get("source") or "").strip().lower()

    if isinstance(msgs_raw, list):
        for m in msgs_raw:
            if not isinstance(m, dict):
                continue
            if m.get("isThought"):
                continue
            role = _normalize_role(str(m.get("role") or m.get("author") or m.get("sender") or ""))
            if not role:
                continue
            text = _clean_blocks(m.get("content") if "content" in m else m.get("text") if "text" in m else m.get("parts"))
            if not text:
                continue
            ts = _to_unix(m.get("created_at") or m.get("ts") or m.get("timestamp") or m.get("time"), now)
            messages.append({"role": role, "content": text, "created_at": ts, "model": str(m.get("model") or "")})
        if not source:
            if chunks is not None or any(str(m.get("role") or "").lower() == "model" for m in msgs_raw if isinstance(m, dict)) or "gemini" in str(raw.get("model") or raw.get("url") or "").lower():
                source = "gemini-web"
            elif "claude" in str(raw.get("model") or raw.get("url") or "").lower():
                source = "claude-web"
            elif any(k in str(raw.get("model") or raw.get("url") or "").lower() for k in ("gpt", "o1", "o3", "o4", "chatgpt")):
                source = "chatgpt-web"
            else:
                source = "other-web"
    elif raw.get("title") and (raw.get("header") in ("Gemini Apps", "Bard") or "gemini" in str(raw.get("titleUrl", "")).lower()):
        # Google Takeout MyActivity.json post
        prompt = re.sub(r"^(?:Prompted|Spurgte|Skrev)\s+", "", _clean_blocks(raw.get("title")), flags=re.I).strip()
        ts = _to_unix(raw.get("time"), now)
        if prompt:
            messages.append({"role": "user", "content": prompt, "created_at": ts, "model": ""})
        subs = raw.get("safeHtmlItem") or raw.get("subtitles") or []
        if isinstance(subs, list):
            ans_parts = []
            for s in subs:
                if isinstance(s, dict):
                    raw_html = str(s.get("html") or s.get("name") or "")
                    plain = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_html)).strip()
                    if plain:
                        ans_parts.append(plain)
            if ans_parts:
                messages.append({"role": "assistant", "content": "\n\n".join(ans_parts), "created_at": ts, "model": "gemini"})
        source = "gemini-web"

    if not messages:
        return None
    if source not in SOURCE_LABELS:
        source = "other-web"
    raw_title = str(raw.get("title") or raw.get("name") or messages[0]["content"].splitlines()[0][:70]).strip()
    title = re.sub(r"^(?:Prompted|Spurgte|Skrev)\s+", "", raw_title, flags=re.I).strip() or SOURCE_LABELS[source]
    ext_id = str(raw.get("external_id") or raw.get("uuid") or raw.get("id") or _short_hash(f"{source}:{title}:{messages[0]['content'][:100]}:{messages[0]['created_at']}")).strip()
    created = _to_unix(raw.get("created_at") or raw.get("create_time"), messages[0]["created_at"])
    updated = _to_unix(raw.get("updated_at") or raw.get("update_time"), messages[-1]["created_at"])
    return {
        "source": source,
        "external_id": ext_id,
        "title": title[:120],
        "url": str(raw.get("url") or raw.get("titleUrl") or "").strip()[:500],
        "model": str(raw.get("model") or ""),
        "created_at": created,
        "updated_at": max(created, updated),
        "messages": messages,
    }


def _parse_json_data(data: Any, now: int) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        for wrapper_key in ("conversations", "chats", "data", "items", "history"):
            if isinstance(data.get(wrapper_key), list):
                return _parse_json_data(data[wrapper_key], now)
        items = [data]
    elif isinstance(data, list):
        items = data
    else:
        return []

    out: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        if isinstance(raw.get("chat"), dict) and ("messages" in raw["chat"] or "history" in raw["chat"]):
            # OpenWebUI eksporterer [{id, title, chat: {messages: [...]}}]
            merged = {**raw["chat"], "id": raw.get("id") or raw["chat"].get("id"), "title": raw.get("title") or raw["chat"].get("title")}
            raw = merged
        if "chat_messages" in raw:
            parsed = _parse_claude_conv(raw, now)
        elif "mapping" in raw:
            parsed = _parse_chatgpt_conv(raw, now)
        else:
            parsed = _parse_gemini_or_generic_conv(raw, now)
        if parsed:
            out.append(parsed)
    return out


_ROLE_HEADING_RE = re.compile(
    r"^(?:#{1,4}\s*|\*\*|__)?(User|Bruger|Du|You|Human|Prompt|Assistant|Assistent|Claude|ChatGPT|GPT|Gemini|AI)(?:\*\*|__)?\s*:\s*(.*)$"
    r"|^(?:#{1,4}\s+|\*\*)(User|Bruger|Du|You|Human|Assistant|Assistent|Claude|ChatGPT|GPT|Gemini|AI)(?:\*\*)?\s*$",
    re.IGNORECASE,
)


def _detect_role_source(markers: list[str]) -> str:
    low = {m.lower() for m in markers}
    if "claude" in low:
        return "claude-web"
    if "chatgpt" in low or "gpt" in low:
        return "chatgpt-web"
    if "gemini" in low:
        return "gemini-web"
    return "markdown"


def _parse_markdown_or_text(text: str, filename: str, now: int) -> list[dict[str, Any]]:
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        return []
    # Hvis brugeren har indsat rå JSON i tekstfeltet, tolkes det som JSON.
    if cleaned[0] in ("{", "["):
        try:
            parsed_json = _parse_json_data(json.loads(cleaned), now)
            if parsed_json:
                return parsed_json
        except ValueError:
            pass

    messages: list[dict[str, Any]] = []
    markers: list[str] = []
    cur_role = "user"
    buf: list[str] = []
    in_fence = False
    title_hint = ""

    for idx, line in enumerate(cleaned.splitlines()):
        stripped = line.strip()
        if idx == 0 and stripped.startswith("# ") and not _ROLE_HEADING_RE.match(stripped):
            title_hint = stripped[2:].strip()
            continue
        if stripped.startswith("```"):
            in_fence = not in_fence
            buf.append(line)
            continue
        if not in_fence:
            m = _ROLE_HEADING_RE.match(stripped)
            if m:
                role_word = m.group(1) or m.group(3) or "user"
                inline_rest = (m.group(2) or "").strip()
                if buf:
                    body = "\n".join(buf).strip()
                    if body:
                        messages.append({"role": cur_role, "content": body, "created_at": now, "model": ""})
                    buf = []
                markers.append(role_word)
                cur_role = _normalize_role(role_word) or "assistant"
                if inline_rest:
                    buf.append(inline_rest)
                continue
        buf.append(line)

    if buf:
        body = "\n".join(buf).strip()
        if body:
            messages.append({"role": cur_role, "content": body, "created_at": now, "model": ""})
    if not messages:
        return []

    source = _detect_role_source(markers)
    stem = Path(filename).stem if filename and filename not in ("indsat.txt", "paste.txt") else ""
    stem = stem.replace("_", " ").replace("-", " ").strip()
    title = title_hint or stem or messages[0]["content"].splitlines()[0][:70].strip() or SOURCE_LABELS[source]
    return [{
        "source": source,
        "external_id": _short_hash(f"{filename}:{cleaned[:400]}:{len(cleaned)}"),
        "title": title[:120],
        "url": "",
        "model": "",
        "created_at": now,
        "updated_at": now,
        "messages": messages,
    }]


_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "maj": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "okt": 10, "nov": 11, "dec": 12}
# "Dec 1, 2026, 10:15:00 AM CET" eller "1. dec. 2026, 10.15.00 CET"
_TAKEOUT_TIME_RE = re.compile(
    r"(?:(\d{1,2})\.?\s+([^\W\d]{3,})\.?|([^\W\d]{3,})\.?\s+(\d{1,2}),)\s*(\d{4}),?\s+(?:kl\.\s*)?(\d{1,2})[.:](\d{2})(?:[.:](\d{2}))?"
    r"\s*([AP]M)?\s*([A-Z]{2,5}(?:[+-]\d{1,2}(?::\d{2})?)?)?"
)


def _takeout_time(line: str) -> int:
    """Tidsstemplet fra en linje i Takeout, eller 0, hvis linjen ikke er et."""
    m = _TAKEOUT_TIME_RE.fullmatch(line.strip())
    month = _MONTHS.get((m[2] or m[3]).lower()[:3]) if m else None
    if not month:
        return 0
    hour = int(m[6]) % 12 + (12 if m[9] == "PM" else 0) if m[9] else int(m[6])
    zone = m[10] or ""
    shift = re.search(r"[+-]\d+", zone)
    offset = int(shift[0]) if shift else {"CET": 1, "CEST": 2}.get(zone, 0)
    try:
        at = datetime(int(m[5]), month, int(m[1] or m[4]), hour, int(m[7]), int(m[8] or 0), tzinfo=timezone(timedelta(hours=offset)))
    except ValueError:
        return 0
    return int(at.timestamp())


def _parse_takeout_html(raw_html: str, filename: str, now: int) -> list[dict[str, Any]]:
    # Google Takeout MyActivity.html (Gemini Apps) eller eksporteret HTML-chat
    if "outer-cell" in raw_html and ("Gemini" in raw_html or "Prompted" in raw_html):
        cells = re.findall(r'<div class="(content-cell[^"]*)">(.*?)</div>', raw_html, flags=re.S | re.I)
        has_body = any("body-1" in cls for cls, _ in cells)
        out: list[dict[str, Any]] = []
        for cls, cell in cells:
            # Hver post har også en tom højrecelle og en "Products:"-celle, som ikke er samtaler.
            if "text-right" in cls or "caption" in cls or (has_body and "body-1" not in cls):
                continue
            plain = re.sub(r"<br\s*/?>", "\n", cell, flags=re.I)
            plain = re.sub(r"<[^>]+>", "", html_lib.unescape(plain)).strip()
            if not plain or len(plain) < 4:
                continue
            lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
            if not lines:
                continue
            prompt = re.sub(r"^(?:Prompted|Spurgte)\s+", "", lines[0], flags=re.I).strip()
            rest = "\n".join(lines[1:]).strip()
            when = next((ln for ln in lines[1:] if _takeout_time(ln)), "")
            at = _takeout_time(when) or now
            msgs = [{"role": "user", "content": prompt, "created_at": at, "model": ""}]
            if rest:
                msgs.append({"role": "assistant", "content": rest, "created_at": at, "model": "gemini"})
            out.append({
                "source": "gemini-web",
                "takeout": True,
                # Ikke cellens nummer: det nyeste står øverst, så numrene flytter sig fra eksport til eksport.
                "external_id": _short_hash(f"takeout:{when or rest}:{prompt[:200]}"),
                "title": prompt[:100] or "Gemini Chat",
                "url": "",
                "model": "gemini",
                "created_at": at,
                "updated_at": at,
                "messages": msgs,
            })
        if out:
            return out
    plain = re.sub(r"<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>", "", raw_html, flags=re.S | re.I)
    plain = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", plain, flags=re.I)
    plain = re.sub(r"<[^>]+>", "", html_lib.unescape(plain))
    return _parse_markdown_or_text(plain, filename, now)


def parse_export_bytes(filename: str, raw_bytes: bytes) -> list[dict[str, Any]]:
    """Indlæser ZIP, JSON, HTML, Markdown eller tekst og afleverer ensartede samtaler."""
    now = int(time.time())
    lower = (filename or "").lower()
    if lower.endswith(".zip") or raw_bytes[:4] == b"PK\x03\x04":
        out: list[dict[str, Any]] = []
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/") and "__MACOSX" not in n]
            # Foretræk conversations.json først, og undgå bruger-/metadatafiler uden beskeder
            skip_json = {"users.json", "projects.json", "shared_conversations.json", "message_feedback.json", "model_comparisons.json"}
            # ChatGPT lægger de samme samtaler i chat.html; uden scripts er der kun sidens titel tilbage.
            has_json = any(Path(n).name.lower().startswith("conversations") and n.lower().endswith(".json") for n in names)
            for name in names:
                base = Path(name).name.lower()
                if base in skip_json or base.startswith(".") or (has_json and base == "chat.html"):
                    continue
                try:
                    info = zf.getinfo(name)
                    if info.file_size > 250 * 1024 * 1024 or info.file_size == 0:
                        continue
                    content = zf.read(name)
                except (KeyError, OSError, zipfile.BadZipFile):
                    continue
                if base.endswith(".json"):
                    try:
                        data = json.loads(content.decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    out.extend(_parse_json_data(data, now))
                elif base.endswith((".md", ".txt")):
                    out.extend(_parse_markdown_or_text(content.decode("utf-8", errors="replace"), base, now))
                elif base.endswith((".html", ".htm")) and ("activity" in base or "chat" in base or "gemini" in base):
                    out.extend(_parse_takeout_html(content.decode("utf-8", errors="replace"), base, now))
        # Fjern eventuelle dubletter inden for samme ZIP
        dedup: dict[tuple[str, str], dict[str, Any]] = {}
        for c in out:
            key = (c["source"], c["external_id"])
            prev = dedup.get(key)
            if not prev or len(c["messages"]) >= len(prev["messages"]):
                dedup[key] = c
        return list(dedup.values())

    decoded = raw_bytes.decode("utf-8", errors="replace")
    if lower.endswith(".json"):
        return _parse_json_data(json.loads(decoded), now)
    if lower.endswith((".html", ".htm")):
        return _parse_takeout_html(decoded, filename, now)
    return _parse_markdown_or_text(decoded, filename, now)


def preview_export(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    convs = parse_export_bytes(filename, raw_bytes)
    by_source: dict[str, int] = {}
    for c in convs:
        s = c["source"]
        by_source[s] = by_source.get(s, 0) + 1
    convs_sorted = sorted(convs, key=lambda c: int(c.get("updated_at") or 0), reverse=True)
    earliest = min((int(c.get("created_at") or 0) for c in convs if c.get("created_at")), default=0)
    latest = max((int(c.get("updated_at") or 0) for c in convs if c.get("updated_at")), default=0)
    return {
        "filename": filename,
        "total": len(convs),
        "by_source": by_source,
        "labels": {k: SOURCE_LABELS.get(k, k) for k in by_source},
        "earliest_at": earliest,
        "latest_at": latest,
        "samples": [
            {
                "source": c["source"],
                "label": SOURCE_LABELS.get(c["source"], c["source"]),
                "color": SOURCE_COLORS.get(c["source"], "#94a3b8"),
                "title": c["title"],
                "messages": len(c["messages"]),
                "updated_at": c["updated_at"],
            }
            for c in convs_sorted[:12]
        ],
    }


def _match_project_id(title: str, first_msg: str, projects: list[dict[str, Any]]) -> str:
    hay_title = (title or "").lower()
    hay_body = (first_msg or "")[:600].lower()
    best_id, best_len = "", 0
    for p in projects:
        name = str(p.get("name") or "").strip().lower()
        if len(name) < 3:
            continue
        if name in hay_title and len(name) + 10 > best_len:
            best_id, best_len = str(p.get("id") or ""), len(name) + 10
        elif len(name) >= 4 and name in hay_body and len(name) > best_len:
            best_id, best_len = str(p.get("id") or ""), len(name)
    return best_id


def _msg_sig(role: str, content: str) -> str:
    norm = " ".join((content or "").split())
    return _short_hash(f"{role}:{norm[:800]}:{len(norm)}")


def _find_chat_by_uid(uid: str) -> dict[str, Any] | None:
    from app.chat_manager import CHATS_DIR, _list_rows, load_chat

    for row in _list_rows():
        if row.get("imported_uid") == uid:
            c = load_chat(row["id"])
            if c:
                return c
    if CHATS_DIR.exists():
        for f in CHATS_DIR.glob("*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                if c.get("imported_uid") == uid or uid in (c.get("owned_uids") or []):
                    return c
            except Exception:
                continue
    return None


def _takeout_key(messages: list[dict[str, Any]]) -> str:
    return "|".join(_msg_sig(str(m.get("role") or ""), str(m.get("content") or "")) for m in messages[:2])


def _takeout_chats() -> dict[str, str]:
    """Gemini-chats efter spørgsmål og svar, så dem med de gamle Takeout-id'er (cellens nummer) genkendes."""
    from app.chat_manager import _list_rows, load_chat

    out: dict[str, str] = {}
    for row in _list_rows():
        if not re.fullmatch(r"ext:gemini-web:[0-9a-f]{16}", str(row.get("imported_uid") or "")):
            continue
        msgs = [m for m in (load_chat(row["id"]) or {}).get("messages") or [] if m.get("imported")]
        if len(msgs) >= 2:  # svaret har datolinjen med og peger derfor på netop den post
            out[_takeout_key(msgs)] = row["id"]
    return out


def upsert_conversation(
    conv: dict[str, Any],
    *,
    projects: list[dict[str, Any]] | None = None,
    forced_project_id: str = "",
    auto: bool = False,
    takeout: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Opretter eller opdaterer en importeret chat uden dubletter.

    Returnerer ("imported" | "updated" | "unchanged" | "skipped", chat_dict).
    """
    from app.chat_manager import CHAT_LOCK, HOME, _save_chat, list_chat_projects, load_chat

    source = str(conv.get("source") or "markdown").strip().lower()
    if source not in SOURCE_LABELS:
        source = "other-web"
    ext_id = str(conv.get("external_id") or "").strip()
    if not ext_id:
        raise ValueError("Samtalen mangler et id")
    uid = f"ext:{source}:{ext_id}"

    raw_msgs = conv.get("messages") or []
    incoming: list[dict[str, Any]] = []
    now = int(time.time())
    for m in raw_msgs:
        if not isinstance(m, dict):
            continue
        content = str(m.get("content") if m.get("content") is not None else m.get("text") or "").strip()
        if not content:
            continue
        role = _normalize_role(str(m.get("role") or "")) or "assistant"
        ts = _to_unix(m.get("created_at") or m.get("ts"), now)
        incoming.append({"role": role, "content": content, "created_at": ts, "model": str(m.get("model") or conv.get("model") or "")})
    if not incoming:
        raise ValueError("Der er ingen beskeder i samtalen")

    if auto and uid in set(sources.hidden()["uids"]):
        return ("skipped", {})
    if not auto:
        sources.unhide("uids", [uid])

    if projects is None:
        projects = list_chat_projects()
    default_prov = _default_provider_for(source)
    title = str(conv.get("title") or SOURCE_LABELS.get(source, "Chat")).strip()[:120] or SOURCE_LABELS[source]
    url = str(conv.get("url") or "").strip()[:500]
    label = SOURCE_LABELS[source]
    color = SOURCE_COLORS[source]

    with CHAT_LOCK:
        existing = _find_chat_by_uid(uid)
        if not existing and takeout and conv.get("takeout") and len(incoming) == 2:
            old_id = takeout.get(_takeout_key(incoming))
            existing = load_chat(old_id) if old_id else None
        if existing:
            fresh = load_chat(existing["id"]) or existing
            if auto and fresh.get("deleted"):
                return ("skipped", fresh)
            existing_msgs = list(fresh.get("messages") or [])
            has_local_continuation = any(not m.get("imported") for m in existing_msgs)
            changed = False

            if not auto and fresh.get("deleted"):
                fresh["deleted"] = 0
                changed = True

            # Hvis et svar på websiden stadig streamede ved sidste synk, opdateres den sidste importerede besked på stedet
            if (
                not has_local_continuation
                and existing_msgs
                and len(incoming) >= len(existing_msgs)
                and existing_msgs[-1].get("imported")
                and existing_msgs[-1].get("role") == incoming[len(existing_msgs) - 1]["role"]
            ):
                cand = incoming[len(existing_msgs) - 1]["content"]
                prev_c = str(existing_msgs[-1].get("content") or "")
                if cand != prev_c and (cand.startswith(prev_c[:120]) or len(existing_msgs) == len(incoming)):
                    existing_msgs[-1] = {
                        **existing_msgs[-1],
                        "content": cand,
                        "created_at": incoming[len(existing_msgs) - 1]["created_at"],
                    }
                    changed = True

            # Hver gemt besked dækker én indkommende, så et nyt "ja" eller "tak" ikke ses som allerede hentet.
            have: dict[str, deque[int]] = {}
            for i, m in enumerate(existing_msgs):
                if m.get("imported"):
                    have.setdefault(_msg_sig(str(m.get("role") or ""), str(m.get("content") or "")), deque()).append(i)
            used_ids = {m.get("id") for m in existing_msgs}
            before: dict[int, list[dict[str, Any]]] = {}  # huller fyldes dér, hvor beskeden hører til
            waiting: list[dict[str, Any]] = []
            for idx, m in enumerate(incoming):
                sig = _msg_sig(m["role"], m["content"])
                if have.get(sig):
                    at = have[sig].popleft()
                    if waiting:
                        before.setdefault(at, []).extend(waiting)
                        waiting = []
                    continue
                mid = f"ext_{_short_hash(f'{uid}:{idx}:{sig}')}"
                if mid in used_ids:
                    mid = f"ext_{secrets.token_hex(8)}"
                used_ids.add(mid)
                waiting.append({
                    "id": mid,
                    "role": m["role"],
                    "content": m["content"],
                    "created_at": m["created_at"],
                    "imported": True,
                    **({"provider": default_prov, "model": m["model"], "imported_source": source} if m["role"] == "assistant" else {}),
                })
                changed = True
            existing_msgs = [x for i, m in enumerate(existing_msgs) for x in (*before.get(i, ()), m)] + waiting

            if forced_project_id and not fresh.get("project_manual"):
                if fresh.get("project_id") != forced_project_id:
                    fresh["project_id"] = forced_project_id
                    changed = True
            if url and fresh.get("external_url") != url:
                fresh["external_url"] = url
                changed = True
            if not fresh.get("custom_title") and title and fresh.get("title") in ("", "Ny opgave", "ChatGPT", "Claude Chat", "Gemini Chat") and fresh.get("title") != title:
                fresh["title"] = title
                changed = True

            if not changed:
                return ("unchanged", fresh)

            fresh["messages"] = existing_msgs
            fresh["updated_at"] = max(int(fresh.get("updated_at") or 0), int(conv.get("updated_at") or existing_msgs[-1]["created_at"] or now))
            fresh["imported_web"] = True
            fresh["imported_source"] = source
            fresh["imported_label"] = label
            fresh["imported_color"] = color
            _save_chat(fresh)
            return ("updated", fresh)

        project_id = forced_project_id or _match_project_id(title, incoming[0]["content"], projects)
        cid = secrets.token_hex(6)
        created_ts = _to_unix(conv.get("created_at"), incoming[0]["created_at"])
        updated_ts = max(created_ts, _to_unix(conv.get("updated_at"), incoming[-1]["created_at"]))
        target_cwd = str(HOME / "projects") if (HOME / "projects").is_dir() else str(HOME)
        chat = {
            "id": cid,
            "imported_uid": uid,
            "imported_web": True,
            "imported_source": source,
            "imported_label": label,
            "imported_color": color,
            **({"external_url": url} if url else {}),
            "text_version": plain_text.VERSION,
            "title": title,
            "cwd": target_cwd,
            "provider": default_prov,
            "model": "",
            "effort": "medium",
            "mode": "auto",
            "surface": "chat",
            "project_id": project_id,
            "created_at": created_ts,
            "updated_at": updated_ts,
            "last_provider": f"ext:{source}",
            "provider_sessions": {},
            "chat_sessions": {},
            "messages": [
                {
                    "id": f"ext_{_short_hash(f'{uid}:{idx}:{_msg_sig(m['role'], m['content'])}')}",
                    "role": m["role"],
                    "content": m["content"],
                    "created_at": m["created_at"],
                    "imported": True,
                    **({"provider": default_prov, "model": m["model"], "imported_source": source} if m["role"] == "assistant" else {}),
                }
                for idx, m in enumerate(incoming)
            ],
        }
        _save_chat(chat)
        return ("imported", chat)


def import_export(
    filename: str,
    raw_bytes: bytes,
    limit: int = 300,
    query: str = "",
    project_id: str = "",
) -> dict[str, Any]:
    from app import history_manager
    from app.chat_manager import list_chat_projects

    convs = parse_export_bytes(filename, raw_bytes)
    convs.sort(key=lambda c: int(c.get("updated_at") or 0), reverse=True)
    q = (query or "").strip().lower()
    if q:
        convs = [c for c in convs if q in c["title"].lower() or any(q in m["content"].lower() for m in c["messages"])]
    convs = convs[: max(1, min(2000, int(limit or 300)))]

    projects = list_chat_projects()
    takeout = _takeout_chats() if any(c.get("takeout") for c in convs) else {}
    stats: dict[str, Any] = {
        "filename": filename,
        "imported": 0,
        "updated": 0,
        "unchanged": 0,
        "skipped": 0,
        "errors": 0,
        "last_chat_id": "",
        "ts": int(time.time()),
    }
    for conv in convs:
        try:
            action, chat = upsert_conversation(conv, projects=projects, forced_project_id=project_id, auto=False, takeout=takeout)
            stats[action] = stats.get(action, 0) + 1
            if chat.get("id") and not stats["last_chat_id"]:
                stats["last_chat_id"] = chat["id"]
        except Exception:
            stats["errors"] += 1

    history_manager._INDEX_CACHE = None
    _record_status({"last_file_import": stats})
    return stats


def import_pasted_text(text: str, title: str = "", project_id: str = "") -> dict[str, Any]:
    from app import history_manager
    from app.chat_manager import list_chat_projects

    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Skriv eller indsæt en samtale først")
    convs = _parse_markdown_or_text(cleaned, f"{title.strip()}.md" if title.strip() else "indsat.txt", int(time.time()))
    if not convs:
        raise ValueError("Kunne ikke finde nogen beskeder i det indsatte")
    if title.strip() and len(convs) == 1:
        convs[0]["title"] = title.strip()[:120]

    projects = list_chat_projects()
    imported = updated = unchanged = 0
    first_chat_id = ""
    for conv in convs:
        action, chat = upsert_conversation(conv, projects=projects, forced_project_id=project_id, auto=False)
        if action == "imported":
            imported += 1
        elif action == "updated":
            updated += 1
        else:
            unchanged += 1
        if chat.get("id") and not first_chat_id:
            first_chat_id = chat["id"]
    history_manager._INDEX_CACHE = None
    _record_status({"last_paste_at": int(time.time()), "last_paste_imported": imported + updated})
    return {"imported": imported, "updated": updated, "unchanged": unchanged, "chat_id": first_chat_id}


def sync_live_chats(items: list[dict[str, Any]], browser_name: str = "", auto: bool = True) -> dict[str, Any]:
    """Modtager én eller flere chats fra browserudvidelsen (enten aktiv fane eller baggrundsliste)."""
    from app import history_manager
    from app.chat_manager import list_chat_projects

    projects = list_chat_projects()
    imported = updated = unchanged = skipped = 0
    results: list[dict[str, Any]] = []
    last_title = ""
    last_source = ""
    now = int(time.time())

    for payload in items[:50]:
        if not isinstance(payload, dict):
            continue
        raw_conv = payload.get("raw_conversation")
        parsed_conv: dict[str, Any] | None = None
        source = str(payload.get("source") or "").strip().lower()
        if isinstance(raw_conv, dict):
            convs = _parse_json_data(raw_conv, now)
            if convs:
                parsed_conv = convs[0]
                if payload.get("url") and not parsed_conv.get("url"):
                    parsed_conv["url"] = str(payload["url"]).strip()[:500]
        if not parsed_conv:
            if source not in ("claude-web", "chatgpt-web", "gemini-web", "other-web"):
                continue
            parsed_conv = {
                "source": source,
                "external_id": str(payload.get("external_id") or "").strip(),
                "title": str(payload.get("title") or "").strip(),
                "url": str(payload.get("url") or "").strip(),
                "model": str(payload.get("model") or "").strip(),
                "created_at": _to_unix(payload.get("created_at"), now),
                "updated_at": _to_unix(payload.get("updated_at"), now),
                "messages": list(payload.get("messages") or []),
            }
        try:
            action, chat = upsert_conversation(parsed_conv, projects=projects, auto=auto)
        except ValueError:
            continue
        if action == "imported":
            imported += 1
        elif action == "updated":
            updated += 1
        elif action == "skipped":
            skipped += 1
        else:
            unchanged += 1
        if chat.get("id"):
            last_title = str(chat.get("title") or last_title)
            last_source = str(parsed_conv.get("source") or last_source)
            results.append({"external_id": parsed_conv["external_id"], "source": parsed_conv["source"], "chat_id": chat["id"], "status": action, "title": chat.get("title", "")})

    if imported or updated:
        history_manager._INDEX_CACHE = None
    if results:
        _record_status({
            "last_live_sync": now,
            "last_live_browser": browser_name,
            "last_live_source": last_source,
            "last_live_title": last_title,
            "live_imported_delta": imported,
            "live_updated_delta": updated,
        })
    return {"imported": imported, "updated": updated, "unchanged": unchanged, "skipped": skipped, "chats": results}


def known_external_timestamps() -> dict[str, int]:
    """Giver udvidelsen { 'claude-web:<id>': updated_at } så den kun henter ændrede chats."""
    from app.chat_manager import _list_rows

    out: dict[str, int] = {}
    for row in _list_rows():
        uid = str(row.get("imported_uid") or "")
        if uid.startswith("ext:"):
            key = uid[4:]  # "<source>:<external_id>"
            out[key] = max(out.get(key, 0), int(row.get("updated_at") or 0))
    for huid in sources.hidden()["uids"]:
        if str(huid).startswith("ext:"):
            out[str(huid)[4:]] = 9_999_999_999  # slettet i hubben: skal ikke hentes igen automatisk
    return out


def export_chat_markdown(chat: dict[str, Any]) -> str:
    title = str(chat.get("title") or "Samtale").strip()
    created = int(chat.get("created_at") or 0)
    date_str = datetime.fromtimestamp(created, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if created else ""
    lines = [f"# {title}", ""]
    meta_bits = []
    if chat.get("imported_label"):
        meta_bits.append(f"Kilde: {chat['imported_label']}")
    if date_str:
        meta_bits.append(f"Oprettet: {date_str}")
    if chat.get("external_url"):
        meta_bits.append(f"Original: {chat['external_url']}")
    if meta_bits:
        lines.append(" · ".join(meta_bits))
        lines.append("")
    for m in chat.get("messages") or []:
        role = "Bruger" if m.get("role") == "user" else "Assistent"
        body = plain_text.said(m).strip()
        if not body:
            continue
        lines.append(f"## {role}")
        lines.append("")
        lines.append(body)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _record_status(update: dict[str, Any]) -> None:
    path = _status_file()
    try:
        with filer.edit(path, {}) as cur:
            if "live_imported_delta" in update:
                cur["live_total_imported"] = int(cur.get("live_total_imported") or 0) + int(update.pop("live_imported_delta") or 0)
            if "live_updated_delta" in update:
                cur["live_total_updated"] = int(cur.get("live_total_updated") or 0) + int(update.pop("live_updated_delta") or 0)
            cur.update(update)
    except Exception:
        pass


def get_status() -> dict[str, Any]:
    from app.chat_manager import _list_rows

    saved = filer.peek(_status_file(), {})
    by_source: dict[str, int] = {}
    for row in _list_rows():
        if row.get("deleted"):
            continue
        src = str(row.get("imported_source") or "")
        if src:
            by_source[src] = by_source.get(src, 0) + 1
    return {
        **(saved if isinstance(saved, dict) else {}),
        "counts": by_source,
        "labels": SOURCE_LABELS,
    }
