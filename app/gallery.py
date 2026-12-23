"""Alt det, agenterne har lavet, på tværs af samtaler: billeder, sider, diagrammer og dokumenter."""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from app.auth import get_current_user
from app.media import DATA_DIR, KINDS, describe, locate

CHATS_DIR = DATA_DIR / "chats"
INDEX_FILE = DATA_DIR / "gallery.json"
VERSION = 2
WAIT = 7 * 86400  # så længe holdes der øje med en fil, der er nævnt, men ikke findes endnu
ALL_KINDS = {**KINDS, ".md": "text"}
GROUPS = {"image": "image", "html": "page", "svg": "diagram", "mermaid": "diagram"}  # resten er dokumenter
MAX_CODE = 400_000
EXCERPT = 1500

# Samme regler for navne og kodeblokke som i media.js.
_EXT = "(?:" + "|".join(sorted((e[1:] for e in ALL_KINDS), key=len, reverse=True)) + ")"
_NAMES = [
    re.compile(rf"`([^`\n]{{1,400}}?\.{_EXT})`", re.I),
    re.compile(rf"\]\(<?([^)>\n]{{1,400}}?\.{_EXT})>?\)", re.I),
    re.compile(rf"(?<![\w/.:~-])((?:~/|/|\./)?[\w.@+-]{{1,200}}(?:/[\w.@+-]{{1,200}}){{0,30}}\.{_EXT})(?![\w/])", re.I),
]
_BLOCK = re.compile(r"```([a-zA-Z0-9_-]*)[^\n]*\n([\s\S]*?)```")
_WRITES = re.compile(r"write|edit|patch|file_change|create", re.I)

router = APIRouter()
_lock = threading.Lock()
_index: dict[str, dict[str, Any]] | None = None
_merged: list[dict[str, Any]] = []
_saved_at = 0.0


def _names(text: str) -> list[str]:
    text = re.sub(r"\S{1000,}", " ", text)
    found: dict[str, None] = {}
    for pattern in _NAMES:
        for m in pattern.finditer(text):
            name = m.group(1).removeprefix("file://")
            if not re.match(r"[a-z]+://", name, re.I):
                found[name] = None
    return list(found)[:60]


def _blocks(text: str) -> list[dict[str, str]]:
    out = []
    for m in _BLOCK.finditer(text):
        lang, code = m.group(1).lower(), m.group(2).strip()
        if len(code) > MAX_CODE:
            continue
        if lang == "mermaid":
            out.append({"kind": "mermaid", "code": code, "name": "Diagram"})
        elif lang in ("svg", "xml", "") and re.match(r"(<\?xml[^>]*>\s*)?<svg[\s>]", code, re.I):
            out.append({"kind": "svg", "code": code, "name": "Tegning"})
        elif re.match(r"<!doctype html|<html[\s>]", code, re.I) or (lang == "html" and len(code) > 200):
            title = re.search(r"<title>([^<]{1,60})</title>", code, re.I)
            out.append({"kind": "html", "code": code, "name": title.group(1).strip() if title else "Side"})
    return out


def _written(m: dict[str, Any]) -> list[str]:
    """Filer, agenten selv har skrevet eller rettet. Dem, den kun har læst, er ikke noget, den har lavet."""
    steps = [*(m.get("steps") or []), *(s for p in m.get("parts") or [] for s in p.get("steps") or [])]
    return [str(s.get("detail") or "") for s in steps if s.get("kind") == "edit"] + [
        str(t.get("input") or "") for t in m.get("tools") or [] if _WRITES.search(str(t.get("name") or ""))]


def _file(name: str, cwd: str) -> dict[str, Any] | None:
    path = locate(name, cwd, ALL_KINDS)
    # Det, brugeren selv har sendt ind, hører ikke til her.
    return None if path is None or path.is_relative_to((DATA_DIR / "uploads").resolve()) else describe(path)


def _title(file: dict[str, Any]) -> str:
    """Overskriften i en side eller et dokument siger mere end filens navn."""
    rule = {"html": r"<title>\s*([^<]{1,80}?)\s*</title>", "text": r"^#\s+(.{1,80}?)\s*$"}.get(file["kind"])
    found = re.search(rule, _start(Path(file["path"])), re.I | re.M) if rule else None
    return html.unescape(re.sub(r"[*_`]", "", found.group(1))) if found else ""


def _start(path: Path, size: int = 4000) -> str:
    with path.open(encoding="utf-8", errors="replace") as f:
        return f.read(size)


def _item(file: dict[str, Any], at: int) -> dict[str, Any]:
    return {**file, "id": hashlib.sha256(file["path"].encode()).hexdigest()[:20], "at": min(at, file["mtime"]) or at}


def _made_in(chat: dict[str, Any]) -> dict[str, Any]:
    """Det, der er lavet i samtalen, og de filer, der kun er nævnt endnu (wait)."""
    messages, cwd = chat.get("messages") or [], str(chat.get("cwd") or "")
    begun = min([int(chat.get("created_at") or 0), *(int(m["created_at"]) for m in messages if m.get("created_at"))])
    found: dict[str, dict[str, Any]] = {}
    wait: dict[str, int] = {}
    for m in messages:
        if m.get("role") != "assistant":
            continue
        at, text = int(m.get("created_at") or chat.get("updated_at") or 0), str(m.get("content") or "")
        for block in _blocks(text):
            key = hashlib.sha256(f"{block['kind']}:{block['code']}".encode()).hexdigest()[:20]
            found[key] = {**block, "id": key, "at": at}
        own = [str(f["path"]) for f in m.get("media") or [] if f.get("path")]
        prose = re.sub(r"```[\s\S]*?```", " ", text)
        for name in dict.fromkeys([*own, *_names("\n".join([prose, *_written(m)]))]):
            file = _file(name, cwd)
            # En fil, der er ældre end samtalen, er kun nævnt og ikke lavet her.
            if file and (name in own or file["mtime"] >= begun - 120):
                item = _item(file, at)
                found[item["id"]] = item
            elif not file:
                wait[name] = at
    return {"made": list(found.values()), "wait": wait, "cwd": cwd, "begun": begun}


def _arrived(entry: dict[str, Any]) -> bool:
    """Filer, der er blevet færdige, efter at samtalen blev læst."""
    here = {name: file for name in entry["wait"] if (file := _file(name, entry["cwd"]))}
    for name, file in here.items():
        at = entry["wait"].pop(name)
        if file["mtime"] >= entry["begun"] - 120:
            item = _item(file, at)
            entry["made"] = [*(i for i in entry["made"] if i["id"] != item["id"]), item]
    return bool(here)


def _read_index() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        return data["chats"] if data.get("version") == VERSION else {}
    except (OSError, ValueError, KeyError, AttributeError):
        return {}


def _refresh() -> list[dict[str, Any]]:
    """Læser kun de samtaler igen, der er ændret siden sidst."""
    global _index, _merged, _saved_at
    with _lock:
        fresh = _index is None
        if _index is None:
            _index = _read_index()
        seen, changed = set(), False
        for f in CHATS_DIR.glob("*.json"):
            try:
                st = f.stat()
                sig = [st.st_mtime_ns, st.st_size]
                seen.add(f.stem)
                old = _index.get(f.stem) or {}
                if old.get("sig") == sig:
                    if old.get("wait") and time.time() - st.st_mtime < WAIT and _arrived(old):
                        changed = True
                    continue
                chat = json.loads(f.read_text(encoding="utf-8"))
                hidden = bool(chat.get("sync_hidden") or chat.get("deleted"))
                _index[f.stem] = {"sig": sig, "title": str(chat.get("title") or "Ny opgave"), **({"made": []} if hidden else _made_in(chat))}
                changed = True
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                continue
        for gone in _index.keys() - seen:
            del _index[gone]
            changed = True
        if changed or fresh:
            newest: dict[str, dict[str, Any]] = {}
            for cid, entry in _index.items():
                for item in entry["made"]:
                    if item["id"] not in newest or newest[item["id"]]["at"] < item["at"]:
                        newest[item["id"]] = {**item, "chat_id": cid, "chat_title": entry["title"], "group": GROUPS.get(item["kind"], "document")}
            _merged = sorted(newest.values(), key=lambda i: i["at"], reverse=True)
        if changed and time.monotonic() - _saved_at > 30:
            _saved_at = time.monotonic()
            tmp = INDEX_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": VERSION, "chats": _index}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(INDEX_FILE)
        return _merged


def recent(offset: int, limit: int, kind: str) -> dict[str, Any]:
    everything = _refresh()
    wanted = [i for i in everything if i["group"] == kind] if kind else everything
    items: list[dict[str, Any]] = []
    at = offset
    while at < len(wanted) and len(items) < limit:
        item = wanted[at]
        at += 1
        if "path" in item:
            # Filen kan være slettet, rettet eller flyttet siden, og reglerne for, hvad der må vises, gælder altid nu.
            try:
                file = _file(item["path"], "")
                if not file:
                    continue
                item = {**item, **file, "title": _title(file)}
                if file["kind"] == "text":
                    item["text"] = _start(Path(file["path"]), EXCERPT)
            except OSError:
                continue
        items.append(item)
    return {"items": items, "next": at if at < len(wanted) else None}


@router.get("/api/media/recent")
async def api_media_recent(offset: int = 0, limit: int = 40, kind: str = "", _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(recent, max(0, offset), min(max(1, limit), 100), kind)
