"""Søg i alt: ord i titler og beskeder i alle samtaler."""
from __future__ import annotations

import asyncio
import json
import re
import threading
from bisect import bisect_right
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request

from app import chat_manager, guests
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


def search(query: str, request: Request | None = None) -> list[dict[str, Any]]:
    words = fold(query[:200]).split()[:8]
    if not words:
        return []
    chats = refresh()
    if request is not None:
        chats = guests.may_see(request, chats)
    hits = [c for c in chats if not c["deleted"] and all(w in c["text"] for w in words)]
    # Først dem, hvor alle ord står i titlen, og ellers de nyeste.
    hits.sort(key=lambda c: (all(w in c["folded"] for w in words), c["updated_at"]), reverse=True)
    out = []
    for c in hits[:LIMIT]:
        found = [m for m in c["messages"] if any(w in m[4] for w in words)]
        item = {k: c[k] for k in ("id", "title", "project_id", "surface", "provider", "updated_at")}
        item |= {"archived": bool(c["archived"]), "title_marks": _ranges(c["title"], words), "count": len(found)}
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
        out.append(item)
    return out


router = APIRouter()


@router.get("/api/search")
async def api_search(request: Request, q: str = "", _user: str = Depends(get_current_user)):
    return {"results": await asyncio.to_thread(search, q, request)}
