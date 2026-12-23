"""Søg i alt: ord i titler og beskeder i alle samtaler."""
from __future__ import annotations

import asyncio
import json
import re
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from app import chat_manager
from app.auth import get_current_user
from app.plain_text import clean

LIMIT = 30
AROUND = 40  # tegn før fundet i uddraget
LENGTH = 150
_MARKS = re.compile(r"```\w*|[*`]+|^\s*(#+|>|\|)\s*|\[(?=[^\]\n]*\]\()|\]\([^)\n]*\)", re.M)  # tegn til opstilling
_DANISH = {"æ": "ae", "ø": "oe", "å": "aa"}
_index: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_lock = threading.Lock()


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
        text = " ".join(_MARKS.sub("", clean(str(m.get("content") or ""))).split())
        if text:
            messages.append((i, str(m.get("id") or ""), m.get("role", ""), text, fold(text)))
    title = str(chat.get("title") or "Ny opgave")
    return {
        "id": chat["id"], "title": title, "folded": fold(title), "messages": messages, "hidden": bool(chat.get("sync_hidden")),
        "archived": chat_manager.is_archived(chat), "deleted": chat.get("deleted") or 0,
        "text": "\n".join([fold(title), *(m[4] for m in messages)]),
        **{k: chat.get(k) or "" for k in ("project_id", "surface", "provider")},
        "updated_at": chat.get("updated_at") or chat.get("created_at") or 0,
    }


def refresh() -> list[dict[str, Any]]:
    """Læser kun de filer, der er ændret siden sidst. De skjulte er kun med, når de er slettet."""
    with _lock:
        files: set[str] = set()
        for path in chat_manager.CHATS_DIR.glob("*.json"):
            try:
                st = path.stat()
                stamp = (st.st_mtime_ns, st.st_size)
                if path.name not in _index or _index[path.name][0] != stamp:
                    _index[path.name] = (stamp, _read(path))
                files.add(path.name)
            except (OSError, ValueError, KeyError, AttributeError):
                continue
        for gone in _index.keys() - files:
            del _index[gone]
        return [chat for _, chat in _index.values() if not chat["hidden"] or chat["deleted"]]


def search(query: str) -> list[dict[str, Any]]:
    words = fold(query[:200]).split()[:8]
    if not words:
        return []
    hits = [c for c in refresh() if not c["deleted"] and all(w in c["text"] for w in words)]
    # Først dem, hvor alle ord står i titlen, og ellers de nyeste.
    hits.sort(key=lambda c: (all(w in c["folded"] for w in words), c["updated_at"]), reverse=True)
    out = []
    for c in hits[:LIMIT]:
        found = [m for m in c["messages"] if any(w in m[4] for w in words)]
        item = {k: c[k] for k in ("id", "title", "project_id", "surface", "provider", "updated_at")}
        item |= {"archived": bool(c["archived"]), "title_marks": _ranges(c["title"], words), "count": len(found)}
        if found:
            # Beskeden med flest af ordene, og ellers den nyeste.
            i, mid, role, text, _ = max(found, key=lambda m: (sum(w in m[4] for w in words), m[0]))
            start = max(0, _ranges(text, words)[0][0] - AROUND)
            if start:
                start = text.rfind(" ", 0, start) + 1
            snippet = ("… " if start else "") + text[start:start + LENGTH] + (" …" if start + LENGTH < len(text) else "")
            item |= {"message_id": mid, "message_index": i, "role": role, "snippet": snippet, "marks": _ranges(snippet, words)}
        out.append(item)
    return out


router = APIRouter()


@router.get("/api/search")
async def api_search(q: str = "", _user: str = Depends(get_current_user)):
    return {"results": await asyncio.to_thread(search, q)}
