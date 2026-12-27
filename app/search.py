"""Søg i alt: inkrementelt SQLite FTS5-indeks over titler, beskeder og evt. terminalhistorik."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import sqlite3
import threading
from bisect import bisect_right
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request

from app import chat_manager, guests
from app.auth import get_current_user
from app.plain_text import clean

LIMIT = 30
AROUND = 40  # tegn før fundet i uddraget
LENGTH = 150
_SCHEMA = 1  # tæl op, når _read eller tabellerne ændres, så indekset bygges forfra
_DEFAULT_DATA_DIR = "/data"
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", _DEFAULT_DATA_DIR))
_INIT_DATA_DIR = DATA_DIR
_INIT_CHATS_DIR = chat_manager.CHATS_DIR
_INIT_ENV_DATA_DIR = os.environ.get("AI_HUB_DATA_DIR")

_MARKS = re.compile(r"```\w*|[*`]+|^\s*(#+|>|\|)\s*|\[(?=[^\]\n]*\]\()|\]\([^)\n]*\)", re.M)  # tegn til opstilling
_DANISH = {"æ": "ae", "ø": "oe", "å": "aa"}
_index: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_lock = threading.Lock()
_db_con: sqlite3.Connection | None = None
_db_con_path: Path | None = None
_fts_enabled: bool = True


def _db_path() -> Path:
    if DATA_DIR != _INIT_DATA_DIR:
        base = DATA_DIR
    elif chat_manager.CHATS_DIR != _INIT_CHATS_DIR:
        base = chat_manager.CHATS_DIR.parent
    elif os.environ.get("AI_HUB_DATA_DIR") != _INIT_ENV_DATA_DIR:
        base = Path(os.environ.get("AI_HUB_DATA_DIR") or _DEFAULT_DATA_DIR)
    else:
        base = DATA_DIR
    return base / "search_fts.sqlite"


def fold(text: str) -> str:
    """Store og små bogstaver er ens, og æ, ø og å kan også skrives ae, oe og aa."""
    text = text.casefold()
    for letter, plain in _DANISH.items():
        text = text.replace(letter, plain)
    return text


def _ranges(text: str, words: list[str]) -> list[list[int]]:
    """Hvor ordene står i den oprindelige tekst, så de kan fremhæves."""
    folded, origin = [], []
    for i, char in enumerate(text):
        for f in fold(char):
            folded.append(f)
            origin.append(i)
    haystack, found = "".join(folded), []
    for word in words:
        at = haystack.find(word)
        while at >= 0 and len(found) < 40:
            found.append([origin[at], origin[at + len(word) - 1] + 1])
            at = haystack.find(word, at + len(word))
    out: list[list[int]] = []
    for start, end in sorted(found):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def _read(path: Path) -> dict[str, Any]:
    chat = json.loads(path.read_text(encoding="utf-8"))
    messages = []
    for i, m in enumerate(chat.get("messages") or []):
        # Indskud under et svar er brugerens egne ord og har deres eget tidspunkt.
        parts = m.get("parts") or []
        for part in parts if any(p.get("t") == "said" for p in parts) else (m,):
            text = " ".join(_MARKS.sub("", clean(str(part.get("content") or part.get("text") or ""))).split())
            if text:
                role = "user" if part.get("t") == "said" else m.get("role", "")
                messages.append((i, str(m.get("id") or ""), role, text, fold(text), part.get("at") or m.get("created_at")))
    title = str(chat.get("title") or "Ny opgave")
    return {
        "id": chat["id"], "title": title, "folded": fold(title), "messages": messages, "hidden": bool(chat.get("sync_hidden")),
        "archived": chat_manager.is_archived(chat), "deleted": chat.get("deleted") or 0,
        "text": "\n".join([fold(title), *(m[4] for m in messages)]),
        **{k: chat.get(k) or "" for k in ("project_id", "surface", "provider")},
        "updated_at": chat.get("updated_at") or chat.get("created_at") or 0,
    }


def _create_fts_table(con: sqlite3.Connection) -> None:
    con.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS chats_fts USING fts5("
        "chat_id UNINDEXED, title, body, tokenize='unicode61')"
    )


def _close_db() -> None:
    global _db_con, _db_con_path
    if _db_con is not None:
        with contextlib.suppress(Exception):
            _db_con.close()
        _db_con = None
        _db_con_path = None
        _index.clear()


def _drop_db(path: Path) -> None:
    """Indekset kan altid bygges igen ud fra samtalerne."""
    _close_db()
    for name in (path.name, f"{path.name}-wal", f"{path.name}-shm"):
        with contextlib.suppress(OSError):
            path.with_name(name).unlink()


def _open_db(path: Path, retry: bool = True) -> tuple[sqlite3.Connection | None, bool]:
    global _db_con, _db_con_path, _fts_enabled
    if _db_con is not None and _db_con_path == path:
        return _db_con, _fts_enabled

    _close_db()

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
        else:
            with contextlib.suppress(OSError):
                os.chmod(path, 0o600)

        con = sqlite3.connect(str(path), check_same_thread=False, timeout=10.0)
        con.execute("PRAGMA journal_mode=WAL")
        if con.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA:
            con.execute("DROP TABLE IF EXISTS indexed_files")
            with contextlib.suppress(sqlite3.OperationalError):  # uden FTS5 kan tabellen ikke fjernes
                con.execute("DROP TABLE IF EXISTS chats_fts")
            con.execute(f"PRAGMA user_version = {_SCHEMA}")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS indexed_files (
                path TEXT PRIMARY KEY,
                mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL,
                chat_id TEXT NOT NULL,
                title TEXT NOT NULL,
                hidden INTEGER NOT NULL,
                deleted INTEGER NOT NULL,
                archived INTEGER NOT NULL,
                project_id TEXT NOT NULL,
                surface TEXT NOT NULL,
                provider TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        con.execute("CREATE INDEX IF NOT EXISTS idx_indexed_chat_id ON indexed_files(chat_id)")
        try:
            _create_fts_table(con)
            _fts_enabled = True
        except sqlite3.OperationalError:
            # FTS5 mangler mod forventning i SQLite -> fald pænt tilbage til in-memory
            _fts_enabled = False
        con.commit()
        _db_con = con
        _db_con_path = path
        return _db_con, _fts_enabled
    except sqlite3.OperationalError:  # fx låst lige nu eller fuld disk: indekset er ikke ødelagt
        _fts_enabled = False
        return None, False
    except sqlite3.DatabaseError:
        if retry:
            _drop_db(path)
            return _open_db(path, retry=False)
        _fts_enabled = False
        return None, False


def _meta_row_to_summary(row: tuple[Any, ...]) -> dict[str, Any]:
    path_name, chat_id, title, hidden, deleted, archived, project_id, surface, provider, updated_at = row
    cached = _index.get(path_name)
    if cached:
        return cached[1]
    return {
        "id": chat_id,
        "title": title,
        "folded": fold(title),
        "messages": [],
        "hidden": bool(hidden),
        "archived": archived,
        "deleted": deleted,
        "text": fold(title),
        "project_id": project_id,
        "surface": surface,
        "provider": provider,
        "updated_at": updated_at,
        "_path_name": path_name,
    }


def _sync_unlocked() -> tuple[sqlite3.Connection | None, bool, list[dict[str, Any]]]:
    path = _db_path()
    con, fts = _open_db(path)
    try:
        return _sync_with(con, fts)
    except sqlite3.OperationalError:
        return _sync_with(None, False)
    except sqlite3.DatabaseError:
        _drop_db(path)
        return _sync_with(None, False)


def _sync_with(con: sqlite3.Connection | None, fts: bool) -> tuple[sqlite3.Connection | None, bool, list[dict[str, Any]]]:
    disk: dict[str, tuple[tuple[int, int], Path]] = {}
    if chat_manager.CHATS_DIR.exists():
        for path in chat_manager.CHATS_DIR.glob("*.json"):
            try:
                st = path.stat()
                disk[path.name] = ((st.st_mtime_ns, st.st_size), path)
            except OSError:
                continue

    # Under en opdatering deler to hubber indekset. Det, vi selv husker, må derfor passe med filen på disken.
    for name in [n for n, (stamp, _) in _index.items() if n not in disk or disk[n][0] != stamp]:
        del _index[name]

    if con is not None and fts:
        existing = {
            row[0]: (row[1], row[2], row[3])
            for row in con.execute("SELECT path, mtime_ns, size, chat_id FROM indexed_files").fetchall()
        }
        gone = [name for name in existing if name not in disk]
        changed: list[tuple[str, tuple[int, int], Path]] = []
        for name, (stamp, path) in disk.items():
            prev = existing.get(name)
            if prev is None or (prev[0], prev[1]) != stamp:
                changed.append((name, stamp, path))

        if gone or changed:
            known = {v[2] for v in existing.values()}
            with con:
                for name in gone:
                    old_cid = existing[name][2]
                    con.execute("DELETE FROM chats_fts WHERE chat_id = ?", (old_cid,))
                    con.execute("DELETE FROM indexed_files WHERE path = ?", (name,))

                for name, stamp, path in changed:
                    try:
                        data = _read(path)
                    except (OSError, ValueError, KeyError, AttributeError):
                        continue
                    old = existing.get(name)
                    if old and old[2] != data["id"]:
                        con.execute("DELETE FROM chats_fts WHERE chat_id = ?", (old[2],))
                    if data["id"] in known:  # ellers gennemsøges hele tabellen for hver ny samtale ved første opbygning
                        con.execute("DELETE FROM chats_fts WHERE chat_id = ?", (data["id"],))
                    con.execute(
                        "INSERT INTO chats_fts(chat_id, title, body) VALUES (?, ?, ?)",
                        (data["id"], data["folded"], "\n".join(m[4] for m in data["messages"])),
                    )
                    con.execute(
                        """
                        INSERT INTO indexed_files(
                            path, mtime_ns, size, chat_id, title, hidden, deleted,
                            archived, project_id, surface, provider, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            mtime_ns=excluded.mtime_ns,
                            size=excluded.size,
                            chat_id=excluded.chat_id,
                            title=excluded.title,
                            hidden=excluded.hidden,
                            deleted=excluded.deleted,
                            archived=excluded.archived,
                            project_id=excluded.project_id,
                            surface=excluded.surface,
                            provider=excluded.provider,
                            updated_at=excluded.updated_at
                        """,
                        (
                            name,
                            stamp[0],
                            stamp[1],
                            str(data["id"]),
                            str(data["title"]),
                            int(bool(data["hidden"])),
                            int(data["deleted"] or 0),
                            int(data["archived"] or 0),
                            str(data["project_id"] or ""),
                            str(data["surface"] or ""),
                            str(data["provider"] or ""),
                            int(data["updated_at"] or 0),
                        ),
                    )
                    _index[name] = (stamp, data)

        rows = con.execute(
            """
            SELECT path, chat_id, title, hidden, deleted, archived, project_id, surface, provider, updated_at
            FROM indexed_files
            WHERE hidden = 0 OR deleted != 0
            """
        ).fetchall()
        return con, True, [_meta_row_to_summary(r) for r in rows]

    # In-memory fallback (også når FTS5 ikke er tilgængelig i SQLite)
    for name, (stamp, path) in disk.items():
        try:
            if name not in _index or _index[name][0] != stamp:
                _index[name] = (stamp, _read(path))
        except (OSError, ValueError, KeyError, AttributeError):
            continue
    return con, False, [chat for _, chat in _index.values() if not chat["hidden"] or chat["deleted"]]


def refresh() -> list[dict[str, Any]]:
    """Læser kun de filer, der er ændret siden sidst. De skjulte er kun med, når de er slettet."""
    with _lock:
        _, _, items = _sync_unlocked()
        return items


def _ensure_full_chat(item: dict[str, Any]) -> dict[str, Any] | None:
    path_name = item.get("_path_name")
    if not path_name:
        return item
    cached = _index.get(path_name)
    if cached:
        return cached[1]
    path = chat_manager.CHATS_DIR / path_name
    try:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        data = _read(path)
        _index[path_name] = (stamp, data)
        return data
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def _fts_query(words: list[str]) -> str:
    """Escaper brugerinput sikkert til FTS5 MATCH-syntaks (prefix-søgning)."""
    tokens: list[str] = []
    for w in words:
        if any(c.isalnum() for c in w):
            escaped = w.replace('"', '""')
            tokens.append(f'"{escaped}"*')
    return " ".join(tokens)


def _parse_date(value: str | None, end_of_day: bool = False) -> int | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        return int(float(raw))
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if end_of_day and len(raw) == 10:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        return int(dt.timestamp())
    except ValueError:
        return None


def _format_chat_hit(c: dict[str, Any], words: list[str]) -> dict[str, Any]:
    found = [m for m in c["messages"] if any(w in m[4] for w in words)]
    item: dict[str, Any] = {k: c[k] for k in ("id", "title", "project_id", "surface", "provider", "updated_at")}
    item |= {"archived": bool(c["archived"]), "title_marks": _ranges(c["title"], words), "count": len(found), "source": "chat"}
    if found:
        # Beskeden med flest af ordene, og ellers den nyeste.
        i, mid, role, text, folded, at = max(found, key=lambda m: (sum(w in m[4] for w in words), m[0]))
        pos = min(folded.index(w) for w in words if w in folded)
        # Fx ø bliver til to tegn. Find kun starten, og beregn markeringer i selve uddraget.
        if len(folded) != len(text):
            pos = bisect_right(range(pos + 1), pos, key=lambda n: len(fold(text[:n]))) - 1
        start = max(0, pos - AROUND)
        if start:
            start = max(start, text.find(" ", start, pos) + 1)  # helst fra et helt ord
        end = start + max(LENGTH, AROUND + max(map(len, words)))
        snippet = ("… " if start else "") + text[start:end] + (" …" if end < len(text) else "")
        item |= {"message_id": mid, "message_index": i, "message_at": at, "role": role, "snippet": snippet, "marks": _ranges(snippet, words)}
    return item


def _search_history_items(
    query: str,
    words: list[str],
    *,
    project: str | None,
    provider: str | None,
    ts_from: int | None,
    ts_to: int | None,
) -> list[dict[str, Any]]:
    from app import history_manager

    try:
        imported_uids = {uid for m in history_manager._chat_metas() if not m.get("deleted") for uid in m.get("uids") or ()}
    except Exception:
        imported_uids = set()

    source_arg = provider or "all"
    found: dict[str, dict[str, Any]] = {}
    try:
        # Hele sætningen søges i al historik. Flere spredte ord og ae/oe/aa findes blandt de 300 nyeste.
        for q in (query.strip(), ""):
            res = history_manager.query_history(source=source_arg, q=q, limit=300, refresh=False)
            found.update({str(it.get("uid") or ""): it for it in res.get("items") or []})
    except Exception:
        return []
    items = list(found.values())

    # Et projekt i hubben kender sine mapper og de tilsvarende projekter i de andre apps.
    chosen = next((p for p in chat_manager.list_chat_projects() if p.get("id") == project), {}) if project else {}
    keys = {project, *(chosen.get("sources") or ())}

    out: list[dict[str, Any]] = []
    for it in items:
        uid = str(it.get("uid") or "")
        if not uid or uid in imported_uids:
            continue
        if provider and it.get("provider") != provider:
            continue
        if project:
            pkey = str(it.get("project_key") or "")
            pid = str(it.get("project_id") or "")
            inside_project = bool(chosen) and history_manager.sources.project_for_folder(str(it.get("cwd") or ""), [chosen]) == project
            if pid not in keys and pkey not in keys and not inside_project:
                continue
        updated_at = int(it.get("updated_at") or 0)
        if ts_from is not None and updated_at < ts_from:
            continue
        if ts_to is not None and updated_at > ts_to:
            continue

        title = str(it.get("title") or "")
        preview = str(it.get("preview") or it.get("cwd") or "")
        cwd = str(it.get("cwd") or "")
        hay = fold(f"{title}\n{preview}\n{cwd}")
        if not all(w in hay for w in words):
            continue

        out.append({
            "id": uid,
            "uid": uid,
            "source": "history",
            "title": title,
            "project_id": str(it.get("project_id") or ""),
            "project_key": str(it.get("project_key") or ""),
            "surface": "history",
            "provider": str(it.get("provider") or ""),
            "provider_label": str(it.get("provider_label") or ""),
            "updated_at": updated_at,
            "archived": False,
            "title_marks": _ranges(title, words),
            "count": 0,
            "snippet": preview,
            "marks": _ranges(preview, words),
            "cwd": cwd,
        })
    return out


def search(
    query: str,
    request: Request | None = None,
    *,
    project: str | None = None,
    provider: str | None = None,
    archived: str = "exclude",
    date_from: str | None = None,
    date_to: str | None = None,
    include_history: bool = False,
) -> list[dict[str, Any]]:
    words = fold(query[:200]).split()[:8]
    if not words:
        return []
    arch_mode = archived if archived in ("exclude", "only", "all") else "exclude"
    ts_from = _parse_date(date_from, end_of_day=False)
    ts_to = _parse_date(date_to, end_of_day=True)

    with _lock:
        con, fts, items = _sync_unlocked()
        fts_q = _fts_query(words) if fts else ""
        candidates: list[dict[str, Any]] = []

        if con is not None and fts and fts_q:
            # unicode61 finder kun starten af ord. Midt i et ord (måler i vandmåler) findes med instr.
            inside = " AND ".join("instr(title || char(10) || body, ?) > 0" for _ in words)
            clauses = [
                "f.chat_id IN (SELECT chat_id FROM chats_fts WHERE chats_fts MATCH ?"
                f" UNION SELECT chat_id FROM chats_fts WHERE {inside})",
                "f.hidden = 0",
                "f.deleted = 0",
            ]
            params: list[Any] = [fts_q, *words]
            if project:
                clauses.append("f.project_id = ?")
                params.append(project)
            if provider:
                clauses.append("f.provider = ?")
                params.append(provider)
            if arch_mode == "exclude":
                clauses.append("f.archived = 0")
            elif arch_mode == "only":
                clauses.append("f.archived != 0")
            if ts_from is not None:
                clauses.append("f.updated_at >= ?")
                params.append(ts_from)
            if ts_to is not None:
                clauses.append("f.updated_at <= ?")
                params.append(ts_to)

            sql = f"""
                SELECT f.path, f.chat_id, f.title, f.hidden, f.deleted, f.archived,
                       f.project_id, f.surface, f.provider, f.updated_at
                FROM indexed_files f
                WHERE {' AND '.join(clauses)}
                ORDER BY f.updated_at DESC
            """
            try:
                rows = con.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                rows = []
            for r in rows:
                loaded = _ensure_full_chat(_meta_row_to_summary(r))
                if loaded and not loaded["deleted"] and not loaded["hidden"]:
                    candidates.append(loaded)
        else:
            for item in items:
                if item["deleted"] or item["hidden"]:
                    continue
                if project and item.get("project_id") != project:
                    continue
                if provider and item.get("provider") != provider:
                    continue
                if arch_mode == "exclude" and item.get("archived"):
                    continue
                if arch_mode == "only" and not item.get("archived"):
                    continue
                upd = int(item.get("updated_at") or 0)
                if ts_from is not None and upd < ts_from:
                    continue
                if ts_to is not None and upd > ts_to:
                    continue
                loaded = _ensure_full_chat(item)
                if loaded and all(w in loaded["text"] for w in words):
                    candidates.append(loaded)

    if request is not None:
        candidates = guests.may_see(request, candidates)

    hits = [_format_chat_hit(c, words) for c in candidates]
    if include_history and arch_mode != "only" and (request is None or guests.current(request) is None):
        hits.extend(
            _search_history_items(
                query,
                words,
                project=project,
                provider=provider,
                ts_from=ts_from,
                ts_to=ts_to,
            )
        )

    # Først dem, hvor alle ord står i titlen, og ellers de nyeste.
    hits.sort(key=lambda h: (all(w in fold(str(h.get("title") or "")) for w in words), int(h.get("updated_at") or 0)), reverse=True)
    return hits[:LIMIT]


router = APIRouter()


@router.get("/api/search")
async def api_search(
    request: Request,
    q: str = "",
    project: str | None = None,
    provider: str | None = None,
    archived: str = "exclude",
    date_from: str | None = None,
    date_to: str | None = None,
    include_history: bool = False,
    _user: str = Depends(get_current_user),
):
    return {
        "results": await asyncio.to_thread(
            search,
            q,
            request,
            project=project,
            provider=provider,
            archived=archived,
            date_from=date_from,
            date_to=date_to,
            include_history=include_history,
        )
    }
