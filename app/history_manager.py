from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from app.chat_manager import CHATS_DIR, _save_chat, load_chat

HOME = Path(os.environ.get("HOME", "/home/aihub"))
_INDEX_CACHE: tuple[float, list[dict[str, Any]]] | None = None
_INDEX_TTL = 45
_SYNC_TASK: asyncio.Task[Any] | None = None


def _decode_claude_dir_name(name: str) -> str:
    # F.eks. "-home-aihub-projects-Server" -> "/home/aihub/projects/Server"
    if not name.startswith("-"):
        return str(HOME / "projects")
    guess = "/" + name[1:].replace("-", "/")
    if Path(guess).is_dir():
        return guess
    return str(HOME / "projects")


# Tekst, som programmerne selv lægger ind i samtalen, og som brugeren aldrig har skrevet.
_MACHINE_TEXT = re.compile(r"<(system-reminder|task-notification|agent-message|local-command-[a-z]+|command-[a-z]+)\b[^>]*>.*?</\1>", re.S)


def _extract_claude_text(content: Any) -> str:
    if isinstance(content, str):
        return _MACHINE_TEXT.sub("", content).strip()
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                parts.append(str(blk["text"]).strip())
        return _MACHINE_TEXT.sub("", "\n".join(parts)).strip()
    return ""


def _scan_claude_dir(base_dir: Path, provider_id: str, label: str, color: str, max_files: int = 350) -> list[dict[str, Any]]:
    proj_root = base_dir / "projects"
    if not proj_root.exists():
        return []

    files: list[tuple[float, Path]] = []
    for p in proj_root.rglob("*.jsonl"):
        if "subagents" in p.parts:
            continue
        try:
            st = p.stat()
            if st.st_size < 200:
                continue
            files.append((st.st_mtime, p))
        except OSError:
            continue

    files.sort(key=lambda x: x[0], reverse=True)
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for mtime, fpath in files[:max_files]:
        sid = fpath.stem
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        title = ""
        cwd = ""
        try:
            with fpath.open("r", encoding="utf-8", errors="replace") as fh:
                for idx, line in enumerate(fh):
                    if idx > 45:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    if not cwd and ev.get("cwd"):
                        cwd = str(ev["cwd"])
                    etype = ev.get("type")
                    if etype == "custom-title" and ev.get("customTitle"):
                        title = str(ev["customTitle"]).strip()
                    elif etype == "summary" and ev.get("summary") and not title:
                        title = str(ev["summary"]).strip()
                    elif etype == "user" and not title and not ev.get("isCompactSummary") and not ev.get("isMeta"):
                        msg = ev.get("message") or {}
                        txt = _extract_claude_text(msg.get("content"))
                        if txt and not txt.startswith("<"):
                            title = txt.splitlines()[0][:90].strip()
                    elif etype == "queue-operation" and ev.get("content") and not title:
                        txt = str(ev["content"]).strip()
                        if txt and not txt.startswith("<"):
                            title = txt.splitlines()[0][:90].strip()
                    if title and cwd:
                        break
        except Exception:
            continue

        if not title:
            title = f"Claude samtale ({sid[:8]})"
        if not cwd or not Path(cwd).is_dir():
            cwd = _decode_claude_dir_name(fpath.parent.name if fpath.parent.parent == proj_root else fpath.parent.parent.name)

        items.append({
            "uid": f"{provider_id}:{sid}",
            "external_id": sid,
            "provider": provider_id,
            "provider_label": label,
            "color": color,
            "title": title,
            "preview": cwd,
            "cwd": cwd,
            "updated_at": int(mtime),
            "source_path": str(fpath),
        })
    return items


def _scan_codex_dir(base_dir: Path, provider_id: str, label: str, color: str, max_files: int = 200) -> list[dict[str, Any]]:
    files: list[tuple[float, Path]] = []
    for sub in ("sessions", "archived_sessions"):
        root = base_dir / sub
        if not root.exists():
            continue
        for p in root.rglob("*.jsonl"):
            try:
                st = p.stat()
                if st.st_size < 200:
                    continue
                files.append((st.st_mtime, p))
            except OSError:
                continue

    files.sort(key=lambda x: x[0], reverse=True)
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for mtime, fpath in files[:max_files]:
        sid = ""
        cwd = ""
        title = ""
        try:
            with fpath.open("r", encoding="utf-8", errors="replace") as fh:
                for idx, line in enumerate(fh):
                    if idx > 80:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    etype = ev.get("type")
                    payload = ev.get("payload") or {}
                    if etype == "session_meta":
                        sid = str(payload.get("id") or sid)
                        cwd = str(payload.get("cwd") or cwd)
                    elif etype == "response_item" and payload.get("role") == "user" and not title:
                        for c in payload.get("content") or []:
                            if isinstance(c, dict) and c.get("text"):
                                t = str(c["text"]).strip()
                                if t and not t.startswith("# AGENTS") and not t.startswith("<environment"):
                                    title = t.splitlines()[0][:90].strip()
                                    break
                    if sid and cwd and title:
                        break
        except Exception:
            continue

        if not sid:
            m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", fpath.name)
            sid = m.group(1) if m else fpath.stem
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        if not title:
            title = f"Codex samtale ({sid[:8]})"
        if not cwd or not Path(cwd).is_dir():
            cwd = str(HOME / "projects")

        items.append({
            "uid": f"{provider_id}:{sid}",
            "external_id": sid,
            "provider": provider_id,
            "provider_label": label,
            "color": color,
            "title": title,
            "preview": cwd,
            "cwd": cwd,
            "updated_at": int(mtime),
            "source_path": str(fpath),
        })
    return items


def _scan_agy_conversations() -> list[dict[str, Any]]:
    db_path = HOME / ".gemini" / "antigravity-cli" / "conversation_summaries.db"
    if not db_path.exists():
        return []
    items: list[dict[str, Any]] = []
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = con.execute(
            """
            SELECT conversation_id, title, preview, last_modified_time, workspace_uris, step_count
            FROM conversation_summaries
            WHERE nesting_depth = 0 AND (parent_conversation_id IS NULL OR parent_conversation_id = '')
            ORDER BY last_modified_time DESC
            LIMIT 300
            """
        ).fetchall()
        con.close()
    except Exception:
        return []

    for cid, title, preview, lmt, ws_uris, step_count in rows:
        ts = int(time.time())
        if lmt:
            try:
                ts = int(datetime.fromisoformat(str(lmt).replace("Z", "+00:00")).timestamp())
            except Exception:
                pass
        cwd = str(HOME / "projects")
        if ws_uris:
            m = re.search(r"file://([^\"'\s,\]]+)", str(ws_uris))
            if m:
                cand = unquote(m.group(1))
                if Path(cand).is_dir():
                    cwd = cand
        items.append({
            "uid": f"agy:{cid}",
            "external_id": str(cid),
            "provider": "agy",
            "provider_label": "Antigravity (agy)",
            "color": "#60a5fa",
            "title": (title or "").strip() or f"Antigravity samtale ({str(cid)[:8]})",
            "preview": (preview or "").strip()[:140] or cwd,
            "cwd": cwd,
            "updated_at": ts,
            "step_count": int(step_count or 0),
            "source_path": str(HOME / ".gemini" / "antigravity-cli" / "brain" / str(cid) / ".system_generated" / "logs" / "transcript.jsonl"),
        })
    return items


def get_history_index(force_refresh: bool = False) -> list[dict[str, Any]]:
    global _INDEX_CACHE
    now = time.time()
    if not force_refresh and _INDEX_CACHE and (now - _INDEX_CACHE[0] < _INDEX_TTL):
        return _INDEX_CACHE[1]

    all_items: list[dict[str, Any]] = []
    all_items.extend(_scan_agy_conversations())
    all_items.extend(_scan_claude_dir(HOME / ".claude", "claude-primary", "Claude (Primary)", "#d97757"))
    all_items.extend(_scan_claude_dir(HOME / ".claude-secondary", "claude-secondary", "Claude (Secondary)", "#c084fc", max_files=150))
    all_items.extend(_scan_codex_dir(HOME / ".codex", "codex", "Codex / GPT (Primary)", "#10a37f"))
    all_items.extend(_scan_codex_dir(HOME / ".codex-secondary", "codex-2", "Codex / GPT (Secondary)", "#14b8a6", max_files=100))

    all_items.sort(key=lambda x: x["updated_at"], reverse=True)
    _INDEX_CACHE = (now, all_items)
    return all_items


def query_history(source: str = "all", q: str = "", limit: int = 80, refresh: bool = False) -> dict[str, Any]:
    items = get_history_index(force_refresh=refresh)
    counts: dict[str, int] = {
        "all": len(items),
        "claude-primary": 0,
        "claude-secondary": 0,
        "codex": 0,
        "codex-2": 0,
        "agy": 0,
    }
    for it in items:
        p = it["provider"]
        counts[p] = counts.get(p, 0) + 1

    filtered = items
    if source and source != "all":
        filtered = [it for it in filtered if it["provider"] == source]
    if q.strip():
        ql = q.strip().lower()
        filtered = [
            it for it in filtered
            if ql in it["title"].lower() or ql in it["preview"].lower() or ql in it["cwd"].lower()
        ]
    return {"counts": counts, "total_filtered": len(filtered), "items": filtered[: max(1, min(300, limit))]}


# Kun de nyeste beskeder beholdes pr. samtale, og en fil læses kun fra det sted, vi nåede til sidst.
_MSG_KEEP = 200
_MSG_MAX_BYTES = 96_000_000
_msg_cache: dict[tuple[str, str], dict[str, Any]] = {}
_msg_lock = threading.Lock()


def _read_from(src: Path, start: int) -> tuple[list[str], int]:
    """Hele linjer fra `start`. En halv linje til sidst gemmes til næste læsning."""
    with src.open("rb") as fh:
        if start > 0:
            fh.seek(start - 1)
            if fh.read(1) != b"\n":
                fh.readline()
        begin = fh.tell()
        raw = fh.read()
    end = raw.rfind(b"\n") + 1
    lines = [ln.decode("utf-8", errors="replace") for ln in raw[:end].split(b"\n") if b'"text"' in ln or b'"content"' in ln or b'"queued_command"' in ln]
    return lines, begin + end


def _load_messages_from_source(item: dict[str, Any], max_messages: int = 30) -> list[dict[str, Any]]:
    src = Path(item.get("source_path") or "")
    provider = item["provider"]
    try:
        st = src.stat()
    except OSError:
        return []
    key = (provider, str(src))
    try:
        with _msg_lock:
            hit = _msg_cache.get(key)
            if hit and hit["inode"] == st.st_ino and st.st_size >= hit["offset"]:
                if st.st_size > hit["offset"]:
                    lines, hit["offset"] = _read_from(src, hit["offset"])
                    hit["msgs"] = (hit["msgs"] + _parse_messages(provider, lines, item))[-_MSG_KEEP:]
            else:
                # Store værktøjssvar kan fylde det meste af filen, så gå længere tilbage, til der er beskeder nok.
                span = 1_000_000
                while True:
                    lines, offset = _read_from(src, max(0, st.st_size - span))
                    msgs = _parse_messages(provider, lines, item)
                    if len(msgs) >= _MSG_KEEP or span >= min(st.st_size, _MSG_MAX_BYTES):
                        break
                    span *= 6
                hit = _msg_cache[key] = {"inode": st.st_ino, "offset": offset, "msgs": msgs[-_MSG_KEEP:]}
            return [dict(m) for m in hit["msgs"][-max_messages:]]
    except Exception:
        return []


def _parse_messages(provider: str, lines: list[str], item: dict[str, Any]) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = []
    if provider in ("claude-primary", "claude-secondary"):
        for line in lines:
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            etype = ev.get("type")
            queued = ev.get("attachment") if etype == "attachment" else None
            if isinstance(queued, dict) and queued.get("type") == "queued_command" and queued.get("commandMode", "prompt") == "prompt":
                # Skrevet af brugeren, mens agenten arbejdede.
                etype, ev = "user", {"message": {"content": queued.get("prompt")}}
            if ev.get("isMeta") or ev.get("isCompactSummary") or ev.get("isSidechain"):
                continue
            if etype in ("user", "assistant"):
                m = ev.get("message") or {}
                txt = _extract_claude_text(m.get("content"))
                if txt and not txt.startswith("<local-command"):
                    msgs.append({
                        "id": secrets.token_hex(4),
                        "role": "user" if etype == "user" else "assistant",
                        "content": txt[:8000],
                        "provider": provider,
                        "model": m.get("model") or "",
                        "created_at": item["updated_at"],
                    })

    elif provider in ("codex", "codex-2"):
        for line in lines:
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "response_item":
                p = ev.get("payload") or {}
                role = p.get("role")
                if role in ("user", "assistant"):
                    parts = [str(c.get("text") or "").strip() for c in (p.get("content") or []) if isinstance(c, dict) and c.get("text")]
                    txt = "\n".join(parts).strip()
                    if txt and not txt.startswith("# AGENTS") and not txt.startswith("<environment"):
                        msgs.append({
                            "id": secrets.token_hex(4),
                            "role": role,
                            "content": txt[:8000],
                            "provider": provider,
                            "model": "",
                            "created_at": item["updated_at"],
                        })

    elif provider == "agy":
        for line in lines:
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            etype = str(ev.get("type") or "")
            raw_content = ev.get("content")
            if not raw_content:
                continue
            if isinstance(raw_content, list):
                raw_content = "\n".join(str(x.get("text") or "") for x in raw_content if isinstance(x, dict))
            txt = str(raw_content).strip()
            if etype == "USER_INPUT":
                m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", txt, re.S)
                if m:
                    txt = m.group(1).strip()
                if not txt or txt.startswith("<SYSTEM_MESSAGE>"):
                    continue
                msgs.append({
                    "id": secrets.token_hex(4),
                    "role": "user",
                    "content": txt[:8000],
                    "provider": "agy",
                    "model": "",
                    "created_at": item["updated_at"],
                })
            elif etype == "PLANNER_RESPONSE" and txt:
                tools = []
                for tc in (ev.get("tool_calls") or []):
                    if isinstance(tc, dict):
                        tools.append({"name": str(tc.get("name") or "tool"), "input": str(tc.get("args") or "")[:200]})
                msgs.append({
                    "id": secrets.token_hex(4),
                    "role": "assistant",
                    "content": txt[:8000],
                    "provider": "agy",
                    "model": str(ev.get("model") or ""),
                    "tools": tools,
                    "created_at": item["updated_at"],
                })
    return msgs


def _chat_owned_uids(chat: dict[str, Any]) -> set[str]:
    uids: set[str] = set()
    if chat.get("imported_uid"):
        uids.add(str(chat["imported_uid"]))
    for prov, sid in (chat.get("provider_sessions") or {}).items():
        if prov and sid:
            uids.add(f"{prov}:{sid}")
    return uids


def _find_existing_imported_chat(uid: str) -> dict[str, Any] | None:
    if not CHATS_DIR.exists():
        return None
    for f in CHATS_DIR.glob("*.json"):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            if uid in _chat_owned_uids(c):
                return c
        except Exception:
            continue
    return None


def _resolve_source_file(chat: dict[str, Any]) -> tuple[str, Path] | None:
    """Finder den live kildefil på disk for en importeret eller CLI-tilknyttet chat."""
    uid = chat.get("imported_uid") or ""
    if uid.startswith("agy:"):
        cid = uid.split(":", 1)[1]
        p = HOME / ".gemini" / "antigravity-cli" / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        return ("agy", p) if p.exists() else None

    src_path = chat.get("source_path")
    if src_path:
        p = Path(src_path)
        if p.exists():
            return (chat.get("provider") or "claude-primary", p)

    ps = chat.get("provider_sessions") or {}
    if ps.get("agy"):
        p = HOME / ".gemini" / "antigravity-cli" / "brain" / ps["agy"] / ".system_generated" / "logs" / "transcript.jsonl"
        if p.exists():
            return ("agy", p)
    return None


def sync_chat_from_disk(chat: dict[str, Any]) -> dict[str, Any]:
    """Hvis kildefilen (Antigravity/Claude/Codex) er opdateret på disk, synkroniseres beskederne straks."""
    from app.chat_manager import _RUNNING_PROCS

    if chat.get("id") in _RUNNING_PROCS:
        return chat
    # Overskriv ikke native multi-provider AI CLI Hub-chats med en enkelt CLI-log
    if not chat.get("imported_uid") or len(chat.get("provider_sessions") or {}) > 1:
        return chat
    resolved = _resolve_source_file(chat)
    if not resolved:
        return chat
    provider, src = resolved
    try:
        mtime = src.stat().st_mtime
    except OSError:
        return chat

    if abs(float(chat.get("source_mtime") or 0.0) - mtime) < 0.01 and len(chat.get("messages", [])) > 1:
        return chat

    fake_item = {
        "provider": provider,
        "source_path": str(src),
        "updated_at": int(mtime),
    }
    fresh_msgs = _load_messages_from_source(fake_item, max_messages=_MSG_KEEP)
    if fresh_msgs:
        chat["messages"] = fresh_msgs
        chat["updated_at"] = max(int(chat.get("updated_at") or 0), int(mtime))
        chat["source_mtime"] = mtime
        chat["source_path"] = str(src)
        _save_chat(chat)
    return chat


def infer_project_id(cwd: str, title: str = "", projects: list[dict[str, Any]] | None = None) -> str:
    """Matcher en samtale automatisk til det mest relevante projekt ud fra mappe og titel."""
    from app.chat_manager import list_chat_projects

    projs = projects if projects is not None else list_chat_projects()
    proj_ids = {p["id"] for p in projs}
    cwd_low = (cwd or "").strip().lower()
    title_low = (title or "").strip().lower()
    hay = f"{cwd_low} {title_low}"

    # 1. Direkte match på specifik projektmappe (spring brede rod-mapper som /home/.../projects over først)
    for p in projs:
        pcwd = str(p.get("cwd") or "").strip().lower().rstrip("/")
        if not pcwd or pcwd.endswith("/projects") or pcwd == str(HOME).lower():
            continue
        if cwd_low == pcwd or cwd_low.startswith(pcwd + "/"):
            return p["id"]

    # 2. Smart nøgleords-matching (Home Assistant, Server & Docker, Apps & Udvikling)
    if "ha" in proj_ids and any(k in hay for k in (
        "home assistant", "home-assistant", "/ha", "hacs", "lovelace", "zigbee", "z2m",
        "dantherm", "qlima", "varmepumpe", "spisestue", "skærm", "sensor", "automation",
        "brændeovn", "braendeovn", "ev-smart", "ev ledger", "sparetilstand", "radar",
        "hue", "lysstyring", "ha-smart", "ha-ev", "elpris",
    )):
        return "ha"

    if "server" in proj_ids and any(k in hay for k in (
        "unraid", "docker", "caddy", "adguard", "unifi", "tailscale",
        "ups", "nut", "proxmox", "unbound", "dns", "nas", "netværk", "server",
    )):
        return "server"

    if "apps" in proj_ids and any(k in hay for k in (
        "ai cli hub", "ai-cli-hub", "ma spotify", "music assistant", "fleetdeck",
        "goxlr", "/codex", "/work", "desktop", "electron", "widget",
        "firmware", "github", "moving cli", "macos", "windows",
    )):
        return "apps"

    return "general" if "general" in proj_ids else ""


def auto_sync_latest_to_chats(limit: int = 25) -> None:
    """Kører i baggrundstråd: holder Chat-Agent opdateret på tværs af ALLE udbydere uden at blokere HTTP-requests."""
    from app.chat_manager import _ACTIVE_RUNS, _RUNNING_PROCS, list_chat_projects

    try:
        all_items = get_history_index(force_refresh=True)
    except Exception:
        return

    # Hent balanceret op til `limit` nyeste samtaler PR. udbyder så Claude (begge konti), Codex/GPT og Antigravity alle kommer med!
    per_prov_count: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for it in all_items:
        p = it.get("provider") or ""
        if per_prov_count.get(p, 0) < limit:
            per_prov_count[p] = per_prov_count.get(p, 0) + 1
            items.append(it)

    existing_by_uid: dict[str, dict[str, Any]] = {}
    if CHATS_DIR.exists():
        for f in CHATS_DIR.glob("*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                for owned_uid in _chat_owned_uids(c):
                    existing_by_uid[owned_uid] = c
            except Exception:
                continue

    projects = list_chat_projects()
    active_providers = {str(r.get("provider") or "") for r in _ACTIVE_RUNS.values()}
    now = int(time.time())

    for it in items:
        uid = it["uid"]
        ex = existing_by_uid.get(uid)
        if ex:
            if ex.get("id") in _RUNNING_PROCS:
                continue
            if ex.get("imported_uid") == uid:
                ex["source_path"] = it.get("source_path") or ex.get("source_path")
                if it["title"] and not ex.get("custom_title") and ex.get("title") != it["title"]:
                    ex["title"] = it["title"]
                if not ex.get("project_id"):
                    ex["project_id"] = infer_project_id(ex.get("cwd", ""), ex.get("title", ""), projects)
                sync_chat_from_disk(ex)
        else:
            if it.get("provider") in active_providers and (now - int(it.get("updated_at") or 0)) < 30:
                continue
            try:
                import_history_item(uid)
            except Exception:
                continue


def auto_categorize_and_sync_all(per_provider: int = 35, recategorize_all: bool = False) -> dict[str, int]:
    """Importerer manglende samtaler fra alle CLI'er (Claude, Codex/GPT, Antigravity) og sorterer dem i projekter."""
    from app.chat_manager import list_chat_projects

    auto_sync_latest_to_chats(limit=per_provider)
    projects = list_chat_projects()
    categorized = 0
    total = 0
    if CHATS_DIR.exists():
        for f in CHATS_DIR.glob("*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
                total += 1
                cur = c.get("project_id") or ""
                if recategorize_all or not cur:
                    target = infer_project_id(c.get("cwd", ""), c.get("title", ""), projects)
                    if target and target != cur:
                        c["project_id"] = target
                        _save_chat(c)
                        categorized += 1
            except Exception:
                continue
    return {"total": total, "categorized": categorized}


async def _history_sync_loop() -> None:
    await asyncio.sleep(1)
    while True:
        try:
            await asyncio.to_thread(auto_sync_latest_to_chats, 20)
        except Exception:
            pass
        await asyncio.sleep(20)


def start_history_sync_loop() -> None:
    global _SYNC_TASK
    if _SYNC_TASK is None or _SYNC_TASK.done():
        _SYNC_TASK = asyncio.create_task(_history_sync_loop())


def import_history_item(uid: str) -> dict[str, Any]:
    existing = _find_existing_imported_chat(uid)
    if existing:
        return sync_chat_from_disk(existing)

    items = {it["uid"]: it for it in get_history_index(force_refresh=False)}
    item = items.get(uid)
    if not item:
        items = {it["uid"]: it for it in get_history_index(force_refresh=True)}
        item = items.get(uid)
    if not item:
        raise ValueError("Samtale ikke fundet i historikken")

    messages = _load_messages_from_source(item, max_messages=_MSG_KEEP)
    if not messages:
        messages = [{
            "id": secrets.token_hex(4),
            "role": "assistant",
            "content": f"*Importeret fra {item['provider_label']}. Skriv videre nedenfor for at fortsætte tråden (`{item['external_id']}`).*",
            "provider": item["provider"],
            "model": "",
            "created_at": item["updated_at"],
        }]

    src_mtime = 0.0
    try:
        src_mtime = Path(item["source_path"]).stat().st_mtime
    except Exception:
        pass

    cid = secrets.token_hex(6)
    chat = {
        "id": cid,
        "imported_uid": uid,
        "source_path": item.get("source_path"),
        "source_mtime": src_mtime,
        "title": item["title"],
        "cwd": item["cwd"],
        "provider": item["provider"],
        "model": "",
        "effort": "medium",
        "project_id": infer_project_id(item["cwd"], item["title"]),
        "created_at": item["updated_at"],
        "updated_at": item["updated_at"],
        "last_provider": item["provider"],
        "provider_sessions": {item["provider"]: item["external_id"]},
        "messages": messages,
    }
    _save_chat(chat)
    return chat


def import_recent_bulk(source: str = "all", limit: int = 15) -> dict[str, Any]:
    data = query_history(source=source, q="", limit=limit, refresh=False)
    imported = 0
    skipped = 0
    for it in data["items"]:
        if _find_existing_imported_chat(it["uid"]):
            skipped += 1
            continue
        try:
            import_history_item(it["uid"])
            imported += 1
        except Exception:
            continue
    return {"imported": imported, "skipped": skipped}
