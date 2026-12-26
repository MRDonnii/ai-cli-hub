"""Siden om reserven og beskederne, når der skiftes. Selve ventetiden ved start ligger i reserve.py."""
from __future__ import annotations

import asyncio
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import filer, handover, push, reserve, sprog
from app.auth import get_current_user

router = APIRouter()
TOLD = reserve.DATA_DIR / "reserve-told.json"  # hvad brugeren har fået besked om
LATE_S = 3600
_task: asyncio.Task[None] | None = None


class Switch(BaseModel):
    to: Literal["reserve", "main", "copy"]


@router.get("/api/reserve")
async def state(_user: str = Depends(get_current_user)) -> dict[str, Any]:
    if not reserve.config():
        return {"on": False}
    now = await asyncio.to_thread(reserve.call, "state")
    return {"on": True, "here": bool(reserve.NAME), "name": reserve.NAME or reserve.config().get("name") or "Reserven", "state": now, "now": int(time.time())}


@router.post("/api/reserve")
async def switch(body: Switch, _user: str = Depends(get_current_user)) -> dict[str, Any]:
    now = await asyncio.to_thread(reserve.call, "state")
    if now is None:
        raise HTTPException(503, "Reserven svarer ikke lige nu.")
    if body.to == "main" and not reserve.NAME or body.to != "main" and reserve.NAME:
        raise HTTPException(409, "Der er allerede skiftet.")
    if body.to == "reserve" and now.get("ready"):
        raise HTTPException(409, f"Reserven kan ikke tage over endnu. {now['ready']}.")
    path = {"reserve": "overtag", "main": "tilbage", "copy": "synk"}[body.to]
    if await asyncio.to_thread(reserve.call, path, True) is None:
        raise HTTPException(503, "Reserven svarer ikke lige nu.")
    return {"ok": True}


async def _tell(key: str, value: Any, text: str) -> None:
    told = filer.read(TOLD, {})
    if told.get(key) == value:
        return
    filer.write(TOLD, {**told, key: value})
    await push.tell("AI CLI Hub", text, topic="reserve")


async def check(now: float | None = None) -> None:
    ts = now or time.time()
    s = await asyncio.to_thread(reserve.call, "state")
    if reserve.NAME:
        if s and s.get("since"):
            await _tell("since", s["since"], sprog.pick(f"{s['main']} svarer ikke, så {s['name']} har taget over. Du kan bare fortsætte.",
                                                       f"{s['main']} is not answering, so {s['name']} has taken over. You can just carry on.") if not s.get("chosen")
                        else sprog.pick(f"Du kører nu på {s['name']}.", f"You are now running on {s['name']}."))
        return
    if s and s.get("returned"):
        more = sprog.pick(" Noget var ændret begge steder. De gamle udgaver er gemt.", " Some things had changed in both places. The old versions are kept.") if s.get("stash") else ""
        await _tell("returned", s["returned"], sprog.pick(f"{s['main']} kører igen og har fået det nye med.", f"{s['main']} is running again, with everything new.") + more)
    # Højst én besked i døgnet om, at kopien ikke er ny.
    last = int((s or {}).get("last_ok") or filer.read(TOLD, {}).get("last_ok") or 0)
    if s and last != filer.read(TOLD, {}).get("last_ok") and ts - (filer.read(TOLD, {}).get("last_ok") or 0) > 600:
        filer.write(TOLD, {**filer.read(TOLD, {}), "last_ok": last})
    if last and ts - last > LATE_S and not (s or {}).get("step"):
        await _tell("late", int(ts // 86400), sprog.pick("Reserven har ikke fået en ny kopi i over en time. Se Indstillinger → Reserve.",
                                                       "The standby has not had a new copy for over an hour. See Settings → Standby."))


async def _loop() -> None:
    await asyncio.sleep(15)
    while True:
        if handover.is_active() and reserve.config():
            try:
                await check()
            except Exception as exc:
                print(f"[AI-CLI-Hub] Reserven kunne ikke tjekkes: {exc!r}", flush=True)
        await asyncio.sleep(60)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())
