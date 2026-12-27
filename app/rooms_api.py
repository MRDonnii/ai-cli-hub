"""Prøverummene på siden. Rummene passer sig selv (se rooms.py). Her bliver de kun vist, stoppet og ryddet op efter."""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from app import handover, rooms
from app import machines_manager as mm
from app.auth import get_current_user

router = APIRouter()
_IMAGE_COMMAND = Path("/usr/local/bin/proeverum")
_OWN_COMMAND = Path(os.environ.get("HOME", "/home/aihub")) / ".local/bin/proeverum"


def _offer_command() -> None:
    """En opdatering uden nyt Docker-billede kan ikke lægge kommandoen i /usr/local/bin, så indtil da ligger den i agenternes egen mappe."""
    code = (Path(__file__).resolve().parent.parent / "bin/proeverum").read_bytes()
    if _IMAGE_COMMAND.is_file() and _IMAGE_COMMAND.read_bytes() == code:
        _OWN_COMMAND.unlink(missing_ok=True)
        return
    if _OWN_COMMAND.is_file() and _OWN_COMMAND.read_bytes() == code:
        return
    _OWN_COMMAND.parent.mkdir(parents=True, exist_ok=True)
    tmp = _OWN_COMMAND.with_name(".proeverum.ny")
    tmp.write_bytes(code)
    tmp.chmod(0o755)
    tmp.replace(_OWN_COMMAND)


async def watch() -> None:
    for step in (_offer_command, lambda: mm.sync_skill(rooms.SKILL_ID, "Prøverum", rooms.SKILL_ABOUT, rooms.SKILL)):
        try:
            await asyncio.to_thread(step)
        except Exception as exc:
            print(f"[AI-CLI-Hub] Prøverum: {exc}", flush=True)
    while True:
        if handover.is_active():
            try:
                await asyncio.to_thread(rooms.sweep)
            except Exception as exc:
                print(f"[AI-CLI-Hub] Prøverum: {exc}", flush=True)
        await asyncio.sleep(60)


@router.get("/api/rooms")
async def api_rooms(_user: str = Depends(get_current_user)):
    found = await asyncio.to_thread(rooms.list_rooms)
    return {"now": time.time(), "rooms": [{k: r[k] for k in ("name", "about", "agent", "since")} for r in found if r["state"] == "run"]}


@router.post("/api/rooms/{name}/stop")
async def api_room_stop(name: str, _user: str = Depends(get_current_user)):
    try:
        await asyncio.to_thread(rooms.stop, name)
    except rooms.RoomError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}
