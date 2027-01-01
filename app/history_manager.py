from __future__ import annotations

import asyncio
import contextlib
import copy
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

from app import changes as file_changes
from app import account_names, accounts, branch, flow, handover, media, plain_text, smart, sources, spoerg
from app.chat_manager import CHATS_DIR, _save_chat, load_chat
from app.context_use import ContextUse

HOME = Path(os.environ.get("HOME", "/home/aihub"))
_INDEX_CACHE: tuple[float, list[dict[str, Any]]] | None = None
_INDEX_TTL = 45
_SAFETY_REFRESH_SEC = 60.0
_LAST_DIR_STAMP: tuple[Any, ...] | None = None
_LAST_FULL_SYNC: float = 0.0
_LAST_SCAN_NS = 0  # hvornår den seneste fulde gennemgang begyndte
_WATCHED = 40  # så mange af de nyeste filer tjekkes for nye linjer mellem de fulde gennemgange
_SYNC_TASK: asyncio.Task[Any] | None = None


def _primary_claude_id() -> str:
    """Finder den primære Claude-konto dynamisk via accounts.listed('claude')."""
    listed = accounts.listed("claude")
    base = next((a["id"] for a in listed if a.get("base")), None)
    if base:
        return str(base)
    if listed:
        return str(listed[0]["id"])
    return "claude-primary"


def _source_dirs_stamp() -> tuple[Any, ...]:
    """Hurtigt mtime_ns/size-fingeraftryk af kildemapper og databaser før fuld filscan."""
    parts: list[Any] = []

    def add(p: Path) -> None:
        try:
            st = p.stat()
            parts.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append((str(p), 0, 0))

    add(accounts.FILE)
    add(sources.CLAUDE_RC_DIR)
    add(sources.AGY_PROJECTS_DIR)
    add(sources.DATA_DIR / "logs")
    remote_root = Path(os.environ.get("AI_HUB_DATA_DIR", str(sources.DATA_DIR))) / "remote_cli"
    add(remote_root)
    if remote_root.is_dir():
        for sub in sorted(remote_root.iterdir()):
            if sub.is_dir():
                add(sub / "_machine.json")
    for acc in accounts.everyone():
        pid = acc["id"]
        base = accounts.home(pid)
        if accounts.is_claude(pid):
            proj_root = base / "projects"
            add(proj_root)
            add(base / "sessions")
            try:
                for sub in sorted(proj_root.iterdir()):
                    if sub.is_dir():
                        add(sub)
                        rc = sub / "remote-control"
                        if rc.is_dir():
                            add(rc)
            except OSError:
                pass
        elif acc["family"] == "codex":
            add(base / "session_index.jsonl")
            add(base / "archived_sessions")
            sess = base / "sessions"
            add(sess)
            try:
                for folder, subs, _files in os.walk(sess):
                    subs.sort()
                    for d in subs:
                        add(Path(folder) / d)
            except OSError:
                pass
            for db in sorted(base.glob("state_*.sqlite*")):
                add(db)
        else:
            agy = base / "antigravity-cli"
            add(agy)
            for db in sorted(agy.glob("conversation_summaries.db*")):
                add(db)
    return tuple(parts)


def _recent_changed() -> bool:
    """Nye linjer i en fil ændrer ikke mappens tid, så de senest brugte samtaler tjekkes hver for sig."""
    for it in (_INDEX_CACHE[1][:_WATCHED] if _INDEX_CACHE else ()):
        try:
            # Lidt slæk, for filsystemets ur er grovere end vores.
            if os.stat(str(it.get("source_path") or "")).st_mtime_ns > _LAST_SCAN_NS - 20_000_000:
                return True
        except (OSError, ValueError):
            continue
    return False


def _decode_claude_dir_name(name: str) -> str:
    # F.eks. "-home-aihub-projects-Server" -> "/home/aihub/projects/Server"
    if not name.startswith("-"):
        return str(HOME / "projects")
    guess = "/" + name[1:].replace("-", "/")
    if Path(guess).is_dir():
        return guess
    return str(HOME / "projects")


def _raw_claude_text(content: Any, notes: bool = False) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                parts.append(str(blk["text"]).strip())
            elif notes and isinstance(blk, dict) and flow.said(blk):
                parts.append(flow.said(blk))
        return "\n".join(parts)
    return ""


def _extract_claude_text(content: Any) -> str:
    return plain_text.clean(_raw_claude_text(content))


# Det første i en samtalefil ændrer sig ikke, så mappe og første besked læses kun én gang pr. fil.
_head_cache: dict[str, dict[str, Any]] = {}
_HEADS = 20_000


def _keep_head(path: Path, head: dict[str, Any]) -> dict[str, Any]:
    while len(_head_cache) >= _HEADS:  # de ældste er oftest filer, der ikke findes mere
        _head_cache.pop(next(iter(_head_cache)), None)
    _head_cache[str(path)] = head
    return head


def _claude_head(path: Path, size: int) -> dict[str, Any]:
    head = _head_cache.get(str(path))
    if head and (head["title"] or head["size"] == size):
        return head
    title = cwd = custom = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"cwd"' not in line and '"user"' not in line and "itle" not in line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                cwd = cwd or str(ev.get("cwd") or "")
                if ev.get("type") == "custom-title" and ev.get("customTitle"):
                    custom = str(ev["customTitle"]).strip()
                elif ev.get("type") == "user" and not ev.get("isMeta") and not ev.get("isCompactSummary"):
                    title = sources.clean_title(_extract_claude_text((ev.get("message") or {}).get("content")))
                if title and cwd:
                    break
    except OSError:
        pass
    head = _keep_head(path, {"size": size, "title": title, "custom": custom, "cwd": cwd})
    return head


def _scan_claude_dir(base_dir: Path, provider_id: str, label: str, color: str, max_files: int = 350) -> list[dict[str, Any]]:
    proj_root = base_dir / "projects"
    if not proj_root.exists():
        return []

    # Samme samtale kan ligge to steder: den fulde fil og en kopi under remote-control/, som starter
    # forfra, hver gang samtalen komprimeres. Kopien bruges kun, når den fulde fil ikke findes.
    by_sid: dict[str, Path] = {}
    for p in list(proj_root.glob("*/*.jsonl")) + list(proj_root.glob("*/*/remote-control/*.jsonl")):
        by_sid.setdefault(p.stem, p)
    files: list[tuple[float, int, Path]] = []
    for p in by_sid.values():
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size >= 200:
            files.append((st.st_mtime, st.st_size, p))
    files.sort(key=lambda x: x[0], reverse=True)

    titles = sources.claude_titles()
    items: list[dict[str, Any]] = []
    for mtime, size, fpath in files[:max_files]:
        sid = fpath.stem
        head = _claude_head(fpath, size)
        cwd = head["cwd"]
        if not cwd or not Path(cwd).is_dir():
            cwd = cwd or _decode_claude_dir_name(fpath.relative_to(proj_root).parts[0])
        items.append({
            "uid": f"{provider_id}:{sid}",
            "external_id": sid,
            "provider": provider_id,
            "provider_label": label,
            "color": color,
            "title": titles.get(sid) or head["custom"] or head["title"] or f"Claude samtale ({sid[:8]})",
            "preview": cwd,
            "cwd": cwd,
            "updated_at": int(mtime),
            "source_path": str(fpath),
            "project_prefix": "claude",
            # Samtaler uden en besked fra brugeren (fx en automatisk opstart) vises ikke i listen.
            "visible": bool(head["title"]),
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
    threads = sources.codex_threads(base_dir)

    for mtime, fpath in files[:max_files]:
        head = _head_cache.get(str(fpath)) or {}
        sid = head.get("sid", "")
        cwd = head.get("cwd", "")
        title = head.get("title", "")
        origin = head.get("origin", "")
        try:
            with fpath.open("r", encoding="utf-8", errors="replace") as fh:
                for idx, line in enumerate(fh if not title else ()):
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
                        origin = str(payload.get("source") or "")
                    elif etype == "response_item" and payload.get("role") == "user" and not title:
                        for c in payload.get("content") or []:
                            if isinstance(c, dict) and c.get("text"):
                                t = str(c["text"]).strip()
                                if t and not t.startswith("# AGENTS") and not t.startswith("<environment"):
                                    title = sources.clean_title(t)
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
        if title:
            _keep_head(fpath, {"sid": sid, "cwd": cwd, "title": title, "origin": origin})
        th = threads.get(sid) or {}
        source = th.get("source") or origin
        has_user = bool(title)
        title = th.get("title") or title or f"Codex samtale ({sid[:8]})"
        cwd = cwd or str(HOME / "projects")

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
            "project_prefix": accounts.codex_tag(provider_id),
            # Arkiverede samtaler og hjælpeagenter vises heller ikke i GPT-appen.
            "visible": has_user and not th.get("archived") and "subagent" not in source and "archived_sessions" not in fpath.parts,
            # Kørsler startet fra en kommandolinje (også hubbens egne) hentes ikke ind som nye samtaler.
            "auto_import": source != "exec",
        })
    return items


def _agy_first_line(cid: str, base: Path) -> str:
    path = base / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
    head = _head_cache.get(str(path))
    if head is None:
        try:
            with path.open("rb") as fh:
                lines = fh.read(200_000).decode("utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        users = [m["content"] for m in _parse_messages("agy", lines, {"updated_at": 0}) if m["role"] == "user"]
        head = {"title": sources.clean_title(users[0]) if users else ""}
        if head["title"]:
            _keep_head(path, head)
    return head["title"]


def _scan_agy_conversations(provider_id: str, base: Path, label: str, color: str) -> list[dict[str, Any]]:
    db_path = base / "conversation_summaries.db"
    if not db_path.exists():
        return []
    items: list[dict[str, Any]] = []
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as con:
            rows = con.execute(
                """
                SELECT conversation_id, title, preview, last_modified_time, workspace_uris, step_count, project_id
                FROM conversation_summaries
                WHERE nesting_depth = 0 AND (parent_conversation_id IS NULL OR parent_conversation_id = '')
                ORDER BY last_modified_time DESC
                LIMIT 300
                """
            ).fetchall()
    except Exception:
        return []

    for cid, title, preview, lmt, ws_uris, step_count, project_id in rows:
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
            "uid": f"{provider_id}:{cid}",
            "external_id": str(cid),
            "provider": provider_id,
            "provider_label": label,
            "color": color,
            "title": (title or "").strip() or sources.clean_title(preview or "") or _agy_first_line(str(cid), base) or f"Antigravity samtale ({str(cid)[:8]})",
            "project_key": f"google:{project_id}" if project_id else "",
            # Agenters egne prøvekørsler i Claudes midlertidige mapper er ikke brugerens samtaler.
            "visible": "file:///tmp/claude-" not in str(ws_uris),
            "preview": (preview or "").strip()[:140] or cwd,
            "cwd": cwd,
            "updated_at": ts,
            "step_count": int(step_count or 0),
            "source_path": str(base / "brain" / str(cid) / ".system_generated" / "logs" / "transcript.jsonl"),
        })
    return items


def get_history_index(force_refresh: bool = False) -> list[dict[str, Any]]:
    global _INDEX_CACHE, _LAST_DIR_STAMP, _LAST_FULL_SYNC, _LAST_SCAN_NS
    now = time.time()
    if not force_refresh and _INDEX_CACHE and (now - _INDEX_CACHE[0] < _INDEX_TTL):
        return _INDEX_CACHE[1]

    _LAST_SCAN_NS = time.time_ns()
    dir_stamp = _source_dirs_stamp()
    all_items: list[dict[str, Any]] = []
    for acc in accounts.everyone():
        pid, first = acc["id"], bool(acc.get("base"))
        base, label = accounts.home(pid), account_names.full({"claude": "Claude", "codex": "Codex / GPT", "agy": "Antigravity (agy)", "grok": "Grok (xAI)"}[acc["family"]], pid)
        if accounts.is_claude(pid):
            all_items.extend(_scan_claude_dir(base, pid, label, accounts.color(pid), max_files=350 if first else 150))
        elif acc["family"] == "codex":
            all_items.extend(_scan_codex_dir(base, pid, label, accounts.color(pid), max_files=200 if first else 100))
        elif acc["family"] == "agy":
            all_items.extend(_scan_agy_conversations(pid, base / "antigravity-cli", label, accounts.color(pid)))

    # Samtaler hentet fra brugerens andre SSH-maskiner (remote_cli/<maskin-id>/...)
    from app import machine_sync
    primary_claude = _primary_claude_id()
    primary_codex = (accounts.ids("codex") or ["codex"])[0]
    primary_agy = (accounts.ids("agy") or ["agy"])[0]
    for rem in machine_sync.list_synced_dirs():
        mid, mname, mroot = rem["id"], rem["name"], rem["path"]
        for sub in sorted(mroot.iterdir()):
            if not sub.is_dir():
                continue
            if sub.name.startswith(".claude"):
                for it in _scan_claude_dir(sub, primary_claude, f"Claude ({mname})", accounts.color(primary_claude), max_files=150):
                    it["uid"] = f"{primary_claude}:remote-{mid}-{it['external_id']}"
                    it["remote_machine"] = mname
                    all_items.append(it)
            elif sub.name.startswith(".codex"):
                for it in _scan_codex_dir(sub, primary_codex, f"ChatGPT ({mname})", accounts.color(primary_codex), max_files=100):
                    it["uid"] = f"{primary_codex}:remote-{mid}-{it['external_id']}"
                    it["remote_machine"] = mname
                    all_items.append(it)
            elif sub.name == ".gemini":
                for it in _scan_agy_conversations(primary_agy, sub / "antigravity-cli", f"Gemini ({mname})", accounts.color(primary_agy)):
                    it["uid"] = f"{primary_agy}:remote-{mid}-{it['external_id']}"
                    it["remote_machine"] = mname
                    all_items.append(it)

    projects = sources.source_projects()
    for it in all_items:
        if "project_key" not in it:
            it["project_key"] = sources.project_key_for_path(it["cwd"], it.get("project_prefix") or "", projects)
        if _throwaway(it["cwd"]):
            it["auto_import"] = False
    all_items.sort(key=lambda x: x["updated_at"], reverse=True)
    _INDEX_CACHE = (now, all_items)
    _LAST_DIR_STAMP = dir_stamp
    _LAST_FULL_SYNC = time.monotonic()
    return all_items


def _throwaway(cwd: str) -> bool:
    """Er samtalen ført i en midlertidig mappe? Dér prøver agenterne ting af, og det er ikke noget, brugeren leder efter."""
    if str(CHATS_DIR).startswith("/tmp/"):  # en prøvehub ligger der selv
        return False
    return cwd == "/tmp" or cwd.startswith("/tmp/") or "/antigravity-cli/brain/" in cwd


def query_history(source: str = "all", q: str = "", limit: int = 80, refresh: bool = False) -> dict[str, Any]:
    from app import chat_import
    from app.chat_manager import _list_rows

    # Det, brugeren har slettet, står under "Slettet for nylig" og skal ikke også stå her.
    gone = {uid for m in _chat_metas() if m["deleted"] for uid in m["uids"]} | set(sources.hidden()["uids"])
    items = [it for it in get_history_index(force_refresh=refresh) if it.get("visible", True) and it["uid"] not in gone and not _throwaway(it["cwd"])]

    # Tag også importerede web-/app-chats (Claude Chat, ChatGPT, Gemini Chat, Markdown) med i den samlede oversigt
    seen_uids = {it["uid"] for it in items}
    for row in _list_rows():
        if row.get("deleted") or not row.get("imported_web"):
            continue
        uid = str(row.get("imported_uid") or f"ext:web:{row['id']}")
        if uid in gone or uid in seen_uids:
            continue
        seen_uids.add(uid)
        src = str(row.get("imported_source") or "other-web")
        items.append({
            "uid": uid,
            "chat_id": row["id"],
            "provider": src,
            "provider_label": str(row.get("imported_label") or chat_import.SOURCE_LABELS.get(src, "Web Chat")),
            "color": str(row.get("imported_color") or chat_import.SOURCE_COLORS.get(src, "#94a3b8")),
            "external_id": uid.rsplit(":", 1)[-1],
            "title": str(row.get("title") or "Samtale"),
            "preview": str(row.get("preview") or ""),
            "cwd": "",
            "updated_at": int(row.get("updated_at") or 0),
            "visible": True,
            "auto_import": False,
        })
    items.sort(key=lambda x: int(x.get("updated_at") or 0), reverse=True)

    counts: dict[str, int] = {
        "all": len(items),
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
_MSG_KEEP = 10_000  # kun et værn mod løbske filer; skærmen viser selv de nyeste og henter resten frem
_OLD_KEEP = 200  # samtaler hentet med den gamle grænse hentes forfra én gang


def _was_cut(chat: dict[str, Any]) -> bool:
    return chat.get("kept") != _MSG_KEEP and len(chat.get("messages") or []) >= _OLD_KEEP - 10


def _codex_setup(src: Path) -> dict[str, str]:
    """Den model og indsats, Codex sidst brugte i samtalen."""
    try:
        with src.open("rb") as fh:
            fh.seek(max(0, src.stat().st_size - 8_000_000))
            lines = [ln for ln in fh.read().split(b"\n") if b'"turn_context"' in ln]
        for line in reversed(lines):
            ev = json.loads(line)
            if ev.get("type") == "turn_context":
                p = ev.get("payload") or {}
                return {k: str(v) for k, v in (("model", p.get("model")), ("effort", p.get("effort"))) if v}
    except (OSError, ValueError):
        pass
    return {}


def _ultracode_there(chat: dict[str, Any], src: Path | None) -> dict[str, Any]:
    """Er Ultracode slået til i Claude-appen eller en terminal, gælder det også her. Claude skriver det i samtalens fil.

    Slået fra dér tæller kun, når det ikke er valgt i hubben: appen begynder altid uden, når den overtager en samtale."""
    if not src:
        return {}
    try:
        with src.open("rb") as fh:
            fh.seek(max(0, src.stat().st_size - 8_000_000))
            lines = [ln for ln in fh.read().split(b"\n") if b'"type":"ultra_effort_' in ln]
    except OSError:
        return {}
    said: list[tuple[str, dict[str, Any]]] = []
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = (ev.get("attachment") or {}).get("type") if ev.get("type") == "attachment" and not ev.get("isSidechain") else ""
        if kind in ("ultra_effort_enter", "ultra_effort_exit"):
            said.append((kind, ev))
    # Et ja til Ultracode for en enkelt besked (ultra_once) må ikke blive til samtalens valg: det første "til" efter det er hubbens eget.
    once = chat.get("ultra_once")
    ours = next((ev for kind, ev in said if kind == "ultra_effort_enter" and _stamp(ev) >= once), None) if once else None
    for kind, ev in reversed(said[-1:]):
        if ev is ours:
            return {}
        picked, on = chat.get("ultracode_at") or 0, kind == "ultra_effort_enter"
        if picked and (not on or _stamp(ev) <= picked) or on == bool(chat.get("ultracode")):
            return {}
        return {"ultracode": "large" if on else False}
    return {}


def _stamp(ev: dict[str, Any]) -> float:
    try:
        return datetime.fromisoformat(str(ev.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def followed(chat: dict[str, Any], fresh: list[dict[str, Any]], src: Path | None) -> dict[str, Any]:
    """Er der svaret uden for hubben med en anden model, skifter samtalen med, så næste besked bruger den samme."""
    provider = str(chat.get("provider") or "")
    if provider == "auto":
        return {}
    known = max((m.get("created_at") or 0 for m in chat.get("messages") or []), default=0)
    after = max(known, chat.get("model_picked_at") or 0) if chat.get("model") else 0
    new = [m for m in fresh if m.get("role") == "assistant" and m.get("provider") == provider and (m.get("created_at") or 0) > after]
    if not new:
        return {}
    if accounts.is_codex(provider):
        return _codex_setup(src) if src else {}
    model = str(new[-1].get("model") or "")
    return {**({"model": model} if model and not model.startswith("<") else {}), **(_ultracode_there(chat, src) if accounts.is_claude(provider) else {})}
_MSG_CHARS = 100_000
_MSG_MAX_BYTES = 96_000_000
_msg_cache: dict[tuple[str, str], dict[str, Any]] = {}
_msg_lock = threading.Lock()
_MSG_ROOM = 150_000_000  # tegn i alt i _msg_cache. Den, der er brugt for længst siden, må gå først og læses igen, når den skal bruges


def _read_from(src: Path, start: int, stop: int | None = None) -> tuple[list[str], int]:
    """Hele linjer fra `start` til `stop` eller filens slutning. En halv linje til sidst gemmes til næste læsning."""
    with src.open("rb") as fh:
        if start > 0:
            fh.seek(start - 1)
            if fh.read(1) != b"\n":
                fh.readline()
        begin = fh.tell()
        raw = fh.read() if stop is None else fh.read(max(0, stop - begin))
    end = raw.rfind(b"\n") + 1
    lines = [ln.decode("utf-8", errors="replace") for ln in raw[:end].split(b"\n") if any(w in ln for w in (b'"text"', b'"content"', b'"queued_command"', b'"FileChange"', b'"tool_calls"', b'"token_count"', b'_call"', b'_call_output"', b'"compacted"', b'"compact_boundary"'))]
    return lines, begin + end


def _msgs_size(msgs: list[dict[str, Any]]) -> int:
    return sum(
        len(str(m.get("content") or ""))
        + (len(str(m["work"])) if "work" in m else 0)
        + (len(str(m["parts"])) if "parts" in m else 0)
        + 128
        for m in msgs
    )


def _load_messages_from_source(item: dict[str, Any], max_messages: int = 30) -> list[dict[str, Any]]:
    src = Path(item.get("source_path") or "")
    provider = item["provider"]
    key = (provider, str(src))
    try:
        st = src.stat()
    except OSError:
        with _msg_lock:
            _msg_cache.pop(key, None)
        return []
    try:
        with _msg_lock:
            hit = _msg_cache.get(key)
            if hit and hit["inode"] == st.st_ino and st.st_size >= hit["offset"]:
                if st.st_size > hit["offset"]:
                    lines, hit["offset"] = _read_from(src, hit["offset"])
                    hit["msgs"] = flow.fold([*hit["msgs"], *_parse_messages(provider, lines, item)])[-_MSG_KEEP:]
                    hit["size"] = _msgs_size(hit["msgs"])
            else:
                # Store værktøjssvar kan fylde det meste af filen, så gå længere tilbage, til der er beskeder nok.
                span = 1_000_000
                while True:
                    lines, offset = _read_from(src, max(0, st.st_size - span))
                    msgs = flow.fold(_parse_messages(provider, lines, item))
                    if len(msgs) >= _MSG_KEEP or span >= min(st.st_size, _MSG_MAX_BYTES):
                        break
                    span *= 6
                kept_msgs = msgs[-_MSG_KEEP:]
                hit = {"inode": st.st_ino, "offset": offset, "msgs": kept_msgs, "size": _msgs_size(kept_msgs)}
            _msg_cache.pop(key, None)
            _msg_cache[key] = hit  # den, der er brugt sidst, står sidst
            while len(_msg_cache) > 1 and sum(h["size"] for h in _msg_cache.values()) > _MSG_ROOM:
                del _msg_cache[next(iter(_msg_cache))]
            return copy.deepcopy(hit["msgs"][-max_messages:])
    except Exception:
        return []


def _event_time(ev: dict[str, Any], fallback: int) -> int:
    ts = ev.get("timestamp") or ev.get("created_at")
    if isinstance(ts, str):
        try:
            return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
        except ValueError:
            pass
    return fallback


def _cap(text: str) -> str:
    return text if len(text) <= _MSG_CHARS else text[:_MSG_CHARS] + "\n\n*(Beskeden er forkortet her. Den ligger i fuld længde i den app, den kommer fra.)*"


def _parse_messages(provider: str, lines: list[str], item: dict[str, Any]) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = []
    context = ContextUse()
    if accounts.is_claude(provider):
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
                etype, ev = "user", {"message": {"content": queued.get("prompt")}, "timestamp": ev.get("timestamp")}
            if ev.get("isMeta") or ev.get("isCompactSummary") or ev.get("isSidechain"):
                continue
            context.claude(ev)
            if ev.get("subtype") == "compact_boundary":
                msgs.append({"role": "shortened"})
            if etype in ("user", "assistant"):
                m = ev.get("message") or {}
                blocks = [b for b in m.get("content") or () if isinstance(b, dict)] if isinstance(m.get("content"), list) else []
                results = {str(b.get("tool_use_id")): bool(b.get("is_error")) for b in blocks if b.get("type") == "tool_result"}
                if results:
                    edit = file_changes.claude_edit(ev.get("toolUseResult"))
                    done = next((i for i, bad in results.items() if not bad), "")
                    msgs.append({"role": "result", "ids": results, "files": {done: [file_changes.summary(edit["p"], [edit])]} if edit else {}, "told": {done: spoerg.told(ev, done)} if done else {}})
                raw = _raw_claude_text(m.get("content"), notes=etype == "assistant")
                txt = plain_text.clean(raw) if etype == "user" else smart.without(raw.strip())  # agentens tekst står, som den er, uden det skjulte mærke
                atts = [*plain_text.files(raw), *media.pictures(blocks)] if etype == "user" else []
                if (txt or atts) and not plain_text.from_machine(m.get("model") or "", txt):
                    msgs.append({
                        **({"attachments": atts} if atts else {}),
                        "id": secrets.token_hex(4),
                        "role": "user" if etype == "user" else "assistant",
                        "content": _cap(txt),
                        "provider": provider,
                        "model": m.get("model") or "",
                        "created_at": _event_time(ev, item["updated_at"]),
                        **({"usage": context.on({})} if etype == "assistant" and context.used else {}),
                    })
                steps = [{"id": str(b.get("id")), **flow.step(str(b.get("name")), b.get("input"))} for b in blocks if b.get("type") == "tool_use"]
                if steps and etype == "assistant":
                    msgs.append({
                        "id": secrets.token_hex(4), "role": "work", "work": steps, "provider": provider, "model": m.get("model") or "",
                        "created_at": _event_time(ev, item["updated_at"]),
                    })

    elif accounts.is_codex(provider):
        for line in lines:
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            context.codex_line(ev)
            if ev.get("type") == "compacted":
                msgs.append({"role": "shortened"})
            elif (ev.get("payload") or {}).get("type") == "token_count" and context.used:
                msgs.append({"role": "usage", "usage": context.on({})})  # kommer efter det, der blev svaret
            changed = (ev.get("payload") or {}).get("item") if ev.get("type") == "event_msg" else None
            if isinstance(changed, dict) and changed.get("type") == "FileChange":
                told, key = file_changes.codex_edits(changed.get("changes")), str(changed.get("id"))
                msgs.append({
                    "id": secrets.token_hex(4), "role": "work", "provider": provider, "model": "", "created_at": _event_time(ev, item["updated_at"]),
                    "work": [{"id": key, **flow.step("file_change", {"path": ", ".join(e["p"] if len(told) == 1 else e["p"].rsplit("/", 1)[-1] for e in told)})}],
                })
                msgs.append({"role": "result", "ids": {key: changed.get("status") == "failed"}, "files": {key: [file_changes.summary(e["p"], [e]) for e in told]}})
            if ev.get("type") == "response_item":
                p = ev.get("payload") or {}
                role = p.get("role")
                call = flow.codex_call(p)
                if call:
                    msgs.append({
                        "id": secrets.token_hex(4), "role": "work", "work": [call], "provider": provider, "model": "",
                        "created_at": _event_time(ev, item["updated_at"]),
                    })
                elif str(p.get("type") or "").endswith("_call_output"):
                    msgs.append({"role": "result", "ids": {str(p.get("call_id")): False}})
                if role in ("user", "assistant"):
                    parts = [str(c.get("text") or "").strip() for c in (p.get("content") or []) if isinstance(c, dict) and c.get("text")]
                    raw = "\n".join(parts)
                    txt = plain_text.clean(raw) if role == "user" else smart.without(raw.strip())
                    atts = plain_text.files(raw) if role == "user" else []
                    if (txt or atts) and not (role == "user" and txt.startswith(("# AGENTS", "<environment"))):
                        msgs.append({
                            **({"attachments": atts} if atts else {}),
                            "id": secrets.token_hex(4),
                            "role": role,
                            "content": _cap(txt),
                            "provider": provider,
                            "model": "",
                            "created_at": _event_time(ev, item["updated_at"]),
                        })

    elif accounts.is_agy(provider):
        edits: dict[str, Any] = {}
        for line in lines:
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            etype = str(ev.get("type") or "")
            at = int(ev.get("step_index") or 0)
            work = []
            for n, call in enumerate(ev.get("tool_calls") or (), at + 1):  # værktøjerne er trinnene lige efter
                name, args = str(call.get("name") or ""), call.get("args")
                work.append({"id": str(n), **flow.step(name, file_changes.unwrap(args))})
                if edit := file_changes.gemini_edit(name, args):
                    edits[str(n)] = edit
            if etype == "GENERIC":
                said = str(ev.get("content") or "")
                bad = "Encountered error in step" in said
                msgs.append({"role": "result", "ids": {str(at): bad}, "files": {str(at): [file_changes.gemini_summary(edits[str(at)], said)]} if str(at) in edits else {}})
                continue
            raw_content = ev.get("content") or ""
            if isinstance(raw_content, list):
                raw_content = "\n".join(str(x.get("text") or "") for x in raw_content if isinstance(x, dict))
            txt = str(raw_content).strip()
            if etype == "USER_INPUT":
                m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", txt, re.S)
                if m:
                    txt = m.group(1).strip()
                atts = plain_text.files(txt)
                txt = plain_text.clean(txt)
                if not (txt or atts) or txt.startswith("<SYSTEM_MESSAGE>"):
                    continue
                msgs.append({
                    **({"attachments": atts} if atts else {}),
                    "id": secrets.token_hex(4),
                    "role": "user",
                    "content": _cap(txt),
                    "provider": provider,
                    "model": "",
                    "created_at": _event_time(ev, item["updated_at"]),
                })
            elif etype == "PLANNER_RESPONSE":
                about = {"provider": provider, "model": str(ev.get("model") or ""), "created_at": _event_time(ev, item["updated_at"])}
                if txt:
                    msgs.append({"id": secrets.token_hex(4), "role": "assistant", "content": _cap(smart.without(txt)), **about})
                if work:
                    msgs.append({"id": secrets.token_hex(4), "role": "work", "work": work, **about})
    return msgs


def _chat_owned_uids(chat: dict[str, Any]) -> set[str]:
    uids: set[str] = set(chat.get("owned_uids") or [])
    if chat.get("imported_uid"):
        uids.add(str(chat["imported_uid"]))
    for key in ("provider_sessions", "chat_sessions"):
        for prov, sid in (chat.get(key) or {}).items():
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


def _from_elsewhere(uid: str) -> bool:
    """Er samtalen hentet fra en anden maskine? Så ligger kilden i spejlet (source_path)."""
    return uid.partition(":")[2].startswith("remote-")


def _resolve_source_file(chat: dict[str, Any]) -> tuple[str, Path] | None:
    """Finder den live kildefil på disk for en importeret eller CLI-tilknyttet chat."""
    uid = chat.get("imported_uid") or ""
    pid, _, cid = uid.partition(":")
    if accounts.is_agy(pid) and not _from_elsewhere(uid):
        p = accounts.home(pid) / "antigravity-cli" / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        return (pid, p) if p.exists() else None

    src_path = chat.get("source_path")
    if src_path:
        p = Path(src_path)
        if p.exists():
            # Ikke chat["provider"], for den skifter, når brugeren vælger en anden model i samtalen.
            return (uid.split(":", 1)[0] or chat.get("provider") or _primary_claude_id(), p)

    # Hubbens egen log rummer kun fortsættelsen og må ikke stå i stedet for samtalen fra den anden maskine.
    if _from_elsewhere(uid):
        return None
    ps = chat.get("provider_sessions") or {}
    for pid in accounts.ids("agy"):
        if ps.get(pid):
            p = accounts.home(pid) / "antigravity-cli" / "brain" / ps[pid] / ".system_generated" / "logs" / "transcript.jsonl"
            if p.exists():
                return (pid, p)
    return None


def sync_chat_from_disk(chat: dict[str, Any]) -> dict[str, Any]:
    """Hvis kildefilen (Antigravity/Claude/Codex) er opdateret på disk, synkroniseres beskederne straks."""
    changes = _source_changes(chat)
    return _save_sync(chat, changes) if changes else chat


def _save_sync(chat: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """Gemmer nyt fra kilden, medmindre samtalen har ændret sig, siden den blev læst. Så er det klar til næste runde."""
    from app.chat_manager import CHAT_LOCK, is_busy, load_chat, save_changes

    with CHAT_LOCK:
        now = load_chat(chat["id"])
        if now is None:
            return chat
        same = [m.get("id") for m in now.get("messages", [])] == [m.get("id") for m in chat.get("messages", [])]
        if is_busy(chat["id"]) or not same:
            return now
        return save_changes(chat["id"], changes) or now


def _never_sent(messages: list[dict[str, Any]], source: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Beskeder skrevet i hubben, som aldrig nåede kilden, fx fordi agenten ikke kunne startes, og fejlen under dem."""
    out: list[dict[str, Any]] = []
    for i, q in enumerate(messages):
        if q["role"] != "user" or not q.get("surface") or q["created_at"] < source[0]["created_at"]:
            continue
        end = next((n for n in range(i + 1, len(messages)) if messages[n]["role"] == "user"), len(messages))
        until = max(m["created_at"] for m in messages[i:end])
        text = q["content"].strip()[:200]
        if end > i + 1 and not any(
            q["created_at"] <= s["created_at"] <= until or (s["role"] == "user" and s["created_at"] >= q["created_at"] and (text in s["content"] if text else bool(s.get("attachments"))))
            for s in source
        ):
            out += messages[i:end]
    return out


def _source_changes(chat: dict[str, Any]) -> dict[str, Any]:
    """Det, der er nyt i kildefilen, uden at gemme noget."""
    from app.chat_manager import is_busy

    if is_busy(str(chat.get("id"))) or (chat.get("resume") or {}).get("why") == "smart":  # en større model går i gang om et øjeblik
        return {}
    uid = str(chat.get("imported_uid") or "")
    # Importerede web-chats må aldrig få beskederne skiftet ud med en agents log.
    if uid.startswith("ext:") or chat.get("imported_web"):
        return {}
    # Overskriv ikke native multi-provider AI CLI Hub-chats med en enkelt CLI-log
    if not chat.get("imported_uid") or len(chat.get("provider_sessions") or {}) > 1 or chat.get("chat_sessions"):
        return {}
    # Ollama har ingen egen samtalefil. Beskederne findes kun i hubben og ville forsvinde.
    if any(m.get("provider") == "ollama" for m in chat.get("messages", [])):
        return {}
    resolved = _resolve_source_file(chat)
    if not resolved:
        return {}
    provider, src = resolved
    try:
        mtime = src.stat().st_mtime
    except OSError:
        return {}

    if abs(float(chat.get("source_mtime") or 0.0) - mtime) < 0.01 and len(chat.get("messages", [])) > 1 and not _was_cut(chat):
        return {}

    fake_item = {
        "provider": provider,
        "source_path": str(src),
        "updated_at": int(mtime),
    }
    fresh_msgs = _load_messages_from_source(fake_item, max_messages=_MSG_KEEP)
    if not fresh_msgs:
        return {}
    # Svar fra et hold af agenter og ekstra svar findes kun i hubben, så dem skal kilden ikke erstatte.
    team = [m for m in chat.get("messages", []) if m.get("provider") == "team" or m.get("agent_role") or m.get("alt_of")]
    branch.keep_ids(chat.get("messages", []), fresh_msgs)
    # Kilden på en anden maskine får aldrig det, der skrives videre her, så alt fra hubben (det har surface) bliver stående.
    away = _from_elsewhere(uid)
    # Et halvt svar findes også kun i hubben. Det bliver stående, til kilden har mere at vise eller samtalen er gået videre.
    cut = next((m for m in chat.get("messages", [])[-1:] if (m.get("interrupted") or m.get("stopped") or m.get("failed")) and m not in team and not away), None)
    question = next((m for m in reversed(chat.get("messages", [])) if m["role"] == "user"), None) if cut else None
    # Det, brugeren skrev, mens svaret blev til, står inde i det halve svar og er ikke spørgsmålet.
    under_way = min((p["at"] for p in (cut or {}).get("parts") or [] if p.get("t") == "said" and p.get("at")), default=float("inf"))
    asked = max((i for i, m in enumerate(fresh_msgs) if m["role"] == "user" and (m.get("created_at") or 0) < under_way), default=-1)
    if question and (asked < 0 or fresh_msgs[asked]["created_at"] < question["created_at"]):
        fresh_msgs = [*fresh_msgs, question, cut]  # stoppet, før spørgsmålet nåede at komme med i kilden
    elif cut and asked >= 0 and fresh_msgs[asked]["created_at"] <= cut["created_at"] and sum(len(m["content"]) for m in fresh_msgs[asked + 1:] if m["role"] == "assistant") < len(cut["content"]):
        fresh_msgs = [*fresh_msgs[:asked + 1], cut]
    # Linjer fra hubben selv under et svar, fx at en større model tog over
    lines = [{**{k: m.get(k) for k in ("role", "provider", "model", "surface", "created_at")}, "id": secrets.token_hex(4), "content": p["text"].strip(), "parts": [p]}
             for m in chat.get("messages", []) if m not in team and m is not cut and not away for p in m.get("parts") or [] if p.get("smart")]
    kept_here = [m for m in chat.get("messages", []) if m.get("surface")] if away else _never_sent(chat.get("messages", []), fresh_msgs)
    only_here = [*team, *lines, *(m for m in kept_here if m not in team and m not in fresh_msgs)]
    if only_here:
        fresh_msgs = sorted([*fresh_msgs, *only_here], key=lambda m: m.get("created_at") or 0)
    return {
        **followed(chat, fresh_msgs, src),
        "kept": _MSG_KEEP,
        "messages": fresh_msgs,
        # Sorteres efter seneste besked. En genstart, der blot rører filen, flytter ikke samtalen.
        "updated_at": int(fresh_msgs[-1].get("created_at") or mtime),
        "source_mtime": mtime,
        "source_path": str(src),
        "text_version": plain_text.VERSION,
        **({"reread": True} if away else {}),
    }


# Let udgave af hver gemt samtale, så hele mappen ikke læses igen ved hver runde.
_chat_meta: dict[str, tuple[int, int, dict[str, Any]]] = {}


def _pick_project(item: dict[str, Any], mapped: dict[str, str], hub_projects: list[dict[str, Any]], current: str = "") -> str:
    """Samtalens projekt: det samme som i appen, ellers det den allerede ligger i, ellers projektet med samme mappe."""
    if current and not any(p["id"] == current for p in hub_projects):
        current = ""
    return mapped.get(item.get("project_key") or "", "") or current or sources.project_for_folder(str(item.get("cwd") or ""), hub_projects)


_sync_lock = threading.Lock()
_recut: set[str] = set()


def _chat_metas() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for f in CHATS_DIR.glob("*.json"):
        key = str(f)
        seen.add(key)
        try:
            st = f.stat()
            hit = _chat_meta.get(key)
            if not hit or hit[0] != st.st_mtime_ns or hit[1] != st.st_size:
                c = json.loads(f.read_text(encoding="utf-8"))
                meta = {k: c.get(k) for k in ("id", "title", "custom_title", "project_id", "project_manual", "imported_uid", "source_path", "source_mtime", "sync_hidden", "text_version", "deleted", "brought_back")}
                meta["uids"] = _chat_owned_uids(c)
                # Gemt, før de interne tekster blev sorteret fra, eller af en ældre udgave, der skar lange svar over.
                meta["cut"] = c.get("text_version") != plain_text.VERSION or _was_cut(c) or any(len(str(m.get("content") or "")) == 8000 for m in c.get("messages") or [])
                # Gemini-samtaler fra andre maskiner stod før stille, selv om filens tid var gemt: læses én gang igen.
                far = str(c.get("imported_uid") or "")
                meta["cut"] = meta["cut"] or (_from_elsewhere(far) and accounts.is_agy(far.partition(":")[0]) and not c.get("reread"))
                hit = _chat_meta[key] = (st.st_mtime_ns, st.st_size, meta)
            out.append(hit[2])
        except Exception:
            continue
    for key in [k for k in _chat_meta if k not in seen]:
        _chat_meta.pop(key, None)
    return out


def auto_sync_latest_to_chats(limit: int = 300, force_refresh: bool = False) -> dict[str, int]:
    """Holder samtaler, navne og projekter ens med Claude, GPT og Google. Kører i en baggrundstråd."""
    from app.chat_manager import CHAT_LOCK, get_active_runs_summary, is_busy, list_chat_projects

    if not _sync_lock.acquire(blocking=False):
        return {"imported": 0, "updated": 0}
    try:
        need_full = (
            force_refresh
            or _INDEX_CACHE is None
            or (time.monotonic() - _LAST_FULL_SYNC) >= _SAFETY_REFRESH_SEC
            or _source_dirs_stamp() != _LAST_DIR_STAMP
            or _recent_changed()
        )
        items = get_history_index(force_refresh=need_full)
        primary_claude = _primary_claude_id()
        project_ids = sources.sync_projects(sources.source_projects())
        hub_projects = list_chat_projects()
        hidden_uids = set(sources.hidden()["uids"])
        owners = {uid: m for m in _chat_metas() for uid in m["uids"]}
        active = {str(r.get("provider") or "") for r in get_active_runs_summary()}
        now = int(time.time())
        count: dict[str, int] = {}
        imported = updated = 0
        for it in items:
            uid, provider = it["uid"], it["provider"]
            count[provider] = count.get(provider, 0) + 1
            meta = owners.get(uid)
            if meta:
                if meta.get("deleted") or meta["imported_uid"] != uid or is_busy(meta["id"]):
                    continue
                try:
                    mtime = Path(it["source_path"]).stat().st_mtime
                except OSError:
                    mtime = float(meta["source_mtime"] or 0)
                def wanted(c: dict[str, Any]) -> dict[str, Any]:
                    title = c.get("title") if c.get("custom_title") else it["title"]
                    current = c.get("project_id") or ""
                    project = current if c.get("project_manual") else _pick_project(it, project_ids, hub_projects, current)
                    return {"title": title, "project_id": project or "", "sync_hidden": not it.get("visible", True) and not c.get("brought_back")}

                same_file = meta["source_path"] == it["source_path"] and abs(float(meta["source_mtime"] or 0) - mtime) < 0.01
                if meta["cut"] and uid not in _recut:
                    _recut.add(uid)  # hentes forfra én gang
                    same_file = False
                if same_file and all((meta[k] or "") == (v or "") for k, v in wanted(meta).items()):
                    continue
                chat = load_chat(meta["id"])
                if not chat:
                    continue
                changes: dict[str, Any] = {}
                if not same_file:
                    changes = _source_changes({**chat, "source_mtime": 0, "source_path": it["source_path"]})
                    changes = {"source_mtime": mtime, "source_path": it["source_path"], **changes}
                # Navn og projekt vælges ud fra det, der er gemt nu, for brugeren kan have ændret dem, mens filen blev læst.
                with CHAT_LOCK:
                    now_chat = load_chat(meta["id"])
                    if now_chat:
                        _save_sync(chat, {**changes, **wanted(now_chat)})
                updated += 1
            else:
                if uid in hidden_uids or not it.get("visible", True) or not it.get("auto_import", True):
                    continue
                # Den anden Claude-konto er kun historik, så herfra hentes ikke mere end de nyeste.
                if count[provider] > (limit if accounts.key(provider) == primary_claude or not accounts.is_claude(provider) else 20):
                    continue
                if provider in active and (now - int(it.get("updated_at") or 0)) < 30:
                    continue
                try:
                    imported += bool(_import_item(it, _pick_project(it, project_ids, hub_projects), auto=True))
                except Exception:
                    continue
        sources.drop_unused_defaults({str(m["project_id"]) for m in _chat_metas() if m["project_id"]})
        return {"imported": imported, "updated": updated}
    finally:
        _sync_lock.release()


def auto_categorize_and_sync_all(per_provider: int = 300, recategorize_all: bool = False) -> dict[str, int]:
    """Knappen "Hent og sortér": henter det hele nu. Samtaler, brugeren selv har flyttet, bliver liggende."""
    res = auto_sync_latest_to_chats(limit=per_provider, force_refresh=True)
    return {"total": len(_chat_metas()), "categorized": res["updated"], **res}


async def _history_sync_loop() -> None:
    said = ""
    await asyncio.sleep(1)
    while True:
        try:
            if handover.is_active():
                from app import machine_sync, putaway

                await asyncio.to_thread(machine_sync.sync_all_machines, False)
                await asyncio.to_thread(auto_sync_latest_to_chats)
                await asyncio.to_thread(putaway.purge)
            said = ""
        except Exception as exc:
            if said != repr(exc):  # den samme fejl kan komme hvert femte sekund, til brugeren har set den
                print(f"Synkronisering fejlede: {exc!r}", flush=True)
            said = repr(exc)
        await asyncio.sleep(5)


def start_history_sync_loop() -> None:
    global _SYNC_TASK
    if _SYNC_TASK is None or _SYNC_TASK.done():
        _SYNC_TASK = asyncio.create_task(_history_sync_loop())


def import_history_item(uid: str) -> dict[str, Any]:
    from app.chat_manager import CHAT_LOCK, list_chat_projects, save_changes

    with CHAT_LOCK:
        existing = _find_existing_imported_chat(uid)
        if existing and existing.get("deleted"):  # bedt om fra historikken: hent den frem
            shown = {"sync_hidden": False, "brought_back": True} if existing.get("sync_hidden") else {}
            existing = save_changes(existing["id"], {"deleted": 0, **shown})  # None: slettet helt imens, og så hentes den forfra
    if existing:  # uden for låsen: filen kan være stor
        return sync_chat_from_disk(existing)

    items = {it["uid"]: it for it in get_history_index(force_refresh=False)}
    item = items.get(uid)
    if not item:
        items = {it["uid"]: it for it in get_history_index(force_refresh=True)}
        item = items.get(uid)
    if not item:
        raise ValueError("Samtale ikke fundet i historikken")

    sources.unhide("uids", [uid])
    mapped = sources.sync_projects(sources.source_projects())
    return _import_item(item, _pick_project(item, mapped, list_chat_projects()))


def _import_item(item: dict[str, Any], project_id: str, auto: bool = False) -> dict[str, Any]:
    """auto: hentet af synkroniseringen. Så kommer den ikke ind, hvis brugeren har slettet den imens, eller den er her allerede."""
    from app.chat_manager import CHAT_LOCK, save_changes

    uid = item["uid"]
    messages = _load_messages_from_source(item, max_messages=_MSG_KEEP)
    if not messages:
        messages = [{
            "id": secrets.token_hex(4),
            "role": "assistant",
            "content": f"*Importeret fra {item['provider_label']}. Skriv videre nedenfor for at fortsætte tråden (`{item['external_id']}`).*",
            "provider": item["provider"],
            "model": "",
            "kept": _MSG_KEEP,
            "created_at": item["updated_at"],
        }]

    src_mtime = 0.0
    try:
        src_mtime = Path(item["source_path"]).stat().st_mtime
    except Exception:
        pass

    # Mappen på en anden maskine findes ikke nødvendigvis her, og så kan agenten ikke startes.
    cwd, far_cwd = item["cwd"], {}
    if item.get("remote_machine") and not Path(cwd).is_dir():
        far_cwd = {"remote_cwd": cwd}
        cwd = str(HOME / "projects") if (HOME / "projects").is_dir() else str(HOME)

    cid = secrets.token_hex(6)
    chat = {
        "id": cid,
        "imported_uid": uid,
        "source_path": item.get("source_path"),
        "source_mtime": src_mtime,
        "kept": _MSG_KEEP,
        "text_version": plain_text.VERSION,
        "title": item["title"],
        "cwd": cwd,
        **far_cwd,
        "provider": item["provider"],
        "model": "",
        "effort": "medium",
        **(_ultracode_there({}, Path(item["source_path"])) if str(item["provider"]).startswith("claude") and item.get("source_path") else {}),
        "project_id": project_id,
        "created_at": item["updated_at"],
        "updated_at": int(messages[-1].get("created_at") or item["updated_at"]),
        "last_provider": f"remote:{item['remote_machine']}" if item.get("remote_machine") else item["provider"],
        "provider_sessions": {} if item.get("remote_machine") else {item["provider"]: item["external_id"]},
        **({"imported_label": item["provider_label"], "imported_color": item.get("color", "")} if item.get("remote_machine") else {}),
        "messages": messages,
    }
    with CHAT_LOCK:
        if auto and uid in sources.hidden()["uids"]:
            return {}
        existing_meta = next((m for m in _chat_metas() if uid in m["uids"]), None)
        if existing_meta:
            if auto:
                return {}
            existing = load_chat(existing_meta["id"])
            if existing and existing.get("deleted"):
                shown = {"sync_hidden": False, "brought_back": True} if existing.get("sync_hidden") else {}
                existing = save_changes(existing["id"], {"deleted": 0, **shown})
            if existing:
                return existing
        _save_chat(chat)
    return chat


def import_recent_bulk(source: str = "all", limit: int = 15) -> dict[str, Any]:
    data = query_history(source=source, q="", limit=limit, refresh=False)
    imported = 0
    skipped = 0
    for it in data["items"]:
        if it["uid"] in sources.hidden()["uids"] or not it.get("visible", True) or not it.get("auto_import", True) or _find_existing_imported_chat(it["uid"]):
            skipped += 1
            continue
        try:
            import_history_item(it["uid"])
            imported += 1
        except Exception:
            continue
    return {"imported": imported, "skipped": skipped}
