"""Arkiv og "Slettet for nylig". Samtalens fil bliver liggende, så den ikke hentes ind igen fra agenterne."""
from __future__ import annotations

import asyncio
import shutil
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import chat_manager as chats, claude_live, prefs, search
from app.auth import get_current_user

KEEP = 30 * 86400


def _mark(chat_id: str, key: str, on: bool) -> None:
    if not chats.load_chat(chat_id):
        raise HTTPException(status_code=404, detail="Samtalen findes ikke")
    chats.save_changes(chat_id, {key: int(time.time()) if on else 0})


def check(chat_id: str) -> None:
    """Der kan ikke skrives i en slettet samtale, før den er hentet frem."""
    if (chats.load_chat(chat_id) or {}).get("deleted"):
        raise HTTPException(status_code=410, detail="Samtalen er slettet. Hent den frem først.")


def wake(chat_id: str) -> None:
    """En besked, der lægges i kø, henter samtalen ud af arkivet. Sendte beskeder gør det af sig selv."""
    check(chat_id)
    if (chats.load_chat(chat_id) or {}).get("archived"):
        chats.save_changes(chat_id, {"archived": 0})


async def delete(chat_id: str, now: bool = False) -> dict[str, Any]:
    """Lægger samtalen under "Slettet for nylig". En tom samtale, eller now, fjernes helt med det samme."""
    chats.cancel_chat(chat_id)
    await claude_live.forget(chat_id)
    chat = chats.load_chat(chat_id)
    if not chat:
        return {"ok": False, "kept": False}
    keep = not now and bool(chat.get("messages") or chat.get("queue"))
    if keep:
        chats.save_changes(chat_id, {"deleted": int(time.time())})
    else:
        _destroy(chat_id)
    return {"ok": True, "kept": keep}


def _destroy(chat_id: str) -> None:
    chats.delete_chat(chat_id)
    prefs.forget(chat_id)
    shutil.rmtree(chats.UPLOADS_DIR / chat_id, ignore_errors=True)


def purge() -> None:
    limit = time.time() - KEEP
    for chat in search.refresh():
        if chat["deleted"] and chat["deleted"] < limit and not chats.is_running(chat["id"]):
            _destroy(chat["id"])


def listing() -> dict[str, list[dict[str, Any]]]:
    purge()
    every = search.refresh()
    def rows(key: str, pick) -> list[dict[str, Any]]:
        found = sorted(filter(pick, every), key=lambda c: c[key], reverse=True)
        return [{k: c[k] for k in ("id", "title", "surface", "provider", "updated_at", key)} for c in found]
    return {
        "archived": rows("archived", lambda c: c["archived"] and not c["deleted"]),
        "deleted": rows("deleted", lambda c: c["deleted"]),
    }


router = APIRouter()


class Archive(BaseModel):
    on: bool = True


@router.get("/api/away")
async def api_away(_user: str = Depends(get_current_user)):
    return await asyncio.to_thread(listing)


@router.post("/api/chats/{chat_id}/archive")
async def api_archive(chat_id: str, body: Archive, _user: str = Depends(get_current_user)):
    try:
        _mark(chat_id, "archived", body.on)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


@router.post("/api/chats/{chat_id}/restore")
async def api_restore(chat_id: str, _user: str = Depends(get_current_user)):
    try:
        _mark(chat_id, "deleted", False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}
