"""Arkiv og "Slettet for nylig". Samtalens fil bliver liggende, så den ikke hentes ind igen fra agenterne."""
from __future__ import annotations

import asyncio
import shutil
import time
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import chat_manager as chats, claude_live, prefs, push, raad, search
from app.auth import get_current_user

KEEP = 30 * 86400


def _mark(chat_id: str, key: str, on: bool) -> None:
    if not chats.save_changes(chat_id, {key: int(time.time()) if on else 0}):
        raise HTTPException(status_code=404, detail="Samtalen findes ikke")
    if on:
        push.forget(chat_id)


def _restore(chat_id: str) -> None:
    """Var samtalen skjult, fordi den er lagt væk hos agenten, skal den alligevel kunne ses, når brugeren henter den frem her."""
    with chats.CHAT_LOCK:
        _mark(chat_id, "deleted", False)
        if (chats.load_chat(chat_id) or {}).get("sync_hidden"):
            chats.save_changes(chat_id, {"sync_hidden": False, "brought_back": True})


def check(chat_id: str) -> None:
    """Der kan ikke skrives i en slettet samtale, før den er hentet frem."""
    if (chats.load_chat(chat_id) or {}).get("deleted"):
        raise HTTPException(status_code=410, detail="Samtalen er slettet. Hent den frem først.")


def wake(chat_id: str) -> None:
    """En besked, der lægges i kø, henter samtalen ud af arkivet. Sendte beskeder gør det af sig selv."""
    check(chat_id)
    if (chats.load_chat(chat_id) or {}).get("archived"):
        chats.save_changes(chat_id, {"archived": 0})


async def delete(chat_id: str, now: int = 0) -> dict[str, Any]:
    """Lægger samtalen under "Slettet for nylig". En tom samtale fjernes helt med det samme.

    now: fjern den helt, hvis den stadig er slettet på det tidspunkt, siden viste. Den kan være hentet frem på en anden enhed.
    """
    if now:
        gone = await asyncio.to_thread(_destroy, chat_id, lambda c: c.get("deleted") == now)
        if not gone and chats.load_chat(chat_id):
            raise HTTPException(status_code=409, detail="Samtalen er hentet frem igen og blev ikke slettet.")
        return {"ok": gone, "kept": False}
    kept = False
    if not _destroy(chat_id, lambda c: not (c.get("messages") or c.get("queue"))):
        kept = bool(chats.save_changes(chat_id, {"deleted": int(time.time())}))
        if not kept:
            return {"ok": False, "kept": False}
        push.forget(chat_id)
    # Mærket er sat først. Ellers kunne den næste i køen nå at gå i gang, når svaret bliver stoppet.
    chats.cancel_chat(chat_id)
    await claude_live.forget(chat_id)
    return {"ok": True, "kept": kept}


def _destroy(chat_id: str, still: Callable[[dict[str, Any]], bool]) -> bool:
    chat = chats.load_chat(chat_id) or {}
    if not chats.delete_chat(chat_id, still):
        return False
    raad.forget(chat)
    prefs.forget(chat_id)
    shutil.rmtree(chats.UPLOADS_DIR / chat_id, ignore_errors=True)
    return True


def purge() -> None:
    limit = time.time() - KEEP
    old = lambda c: 0 < (c.get("deleted") or 0) < limit and not chats.is_running(c["id"])
    for chat in filter(old, search.refresh()):
        _destroy(chat["id"], old)  # prøves igen på samtalen, som den er nu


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
        _restore(chat_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}
