"""Ruterne til siden Maskiner: maskiner, containere, testmaskiner og deres skærm."""
from __future__ import annotations

import asyncio
import subprocess
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import BaseModel, Field

from app import machines_manager as mm
from app import vms
from app.auth import _own_page, get_current_user, get_ws_user
from app.session_manager import create_session

router = APIRouter()
_ADD_CODES = ("key_needed", "password_wrong", "password_only", "host_changed")


class MachineBody(BaseModel):
    kind: str = "ssh"
    name: str = ""
    host: str = ""
    user: str = ""
    port: int | None = None
    # repr=False: koden må ikke kunne ende i en log.
    password: str = Field("", repr=False)
    store_password: bool = False
    url: str = ""
    api_key: str = Field("", repr=False)
    trust: bool = False
    note: str = ""


class MachinePatch(BaseModel):
    name: str | None = None
    note: str | None = None


class ActionBody(BaseModel):
    action: str


class MachineTerminalBody(BaseModel):
    container: str | None = None


class VmBody(BaseModel):
    system: str
    language: str = "da"
    title: str = ""
    ram: int | None = None
    disk: int | None = None
    cpu: int | None = None
    storage: str = ""
    desktop: bool = False
    iso: str = ""


class TypeBody(BaseModel):
    text: str = Field(max_length=5000, repr=False)


async def _call(fn, *args) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except KeyError:
        raise HTTPException(status_code=404, detail="Ukendt maskine")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (RuntimeError, OSError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except subprocess.SubprocessError:
        raise HTTPException(status_code=502, detail="Det gik ikke. Prøv igen.")


async def startup(first: bool = True) -> None:
    # Terminaler fra før lukkes kun, når containeren er ny. Ellers er de stadig i brug.
    for step in (mm.sync_agent_skill, vms.sync_agent_skill, vms.resume_jobs, *((mm.close_old_terminals,) if first else ())):
        try:
            await asyncio.to_thread(step)
        except Exception as exc:  # en fejl her må ikke holde hubben nede
            print(f"[AI-CLI-Hub] Maskiner: {exc}", flush=True)


# --- Maskiner ---

@router.get("/api/machines")
async def api_machines(_user: str = Depends(get_current_user)):
    return await _call(mm.overview)


@router.get("/api/machines/key")
async def api_machine_key(_user: str = Depends(get_current_user)):
    return await _call(mm.public_key)


@router.post("/api/machines")
async def api_machine_add(body: MachineBody, _user: str = Depends(get_current_user)):
    def add() -> dict[str, Any]:
        try:
            return mm.add_machine(body.model_dump())
        except mm.MachineError as exc:
            if exc.code not in _ADD_CODES:
                raise
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc), "command": "", **getattr(exc, "command", {})})

    return {"machine": await _call(add)}


@router.patch("/api/machines/{mid}")
async def api_machine_update(mid: str, body: MachinePatch, _user: str = Depends(get_current_user)):
    return {"machine": await _call(mm.update_machine, mid, body.name, body.note)}


@router.post("/api/machines/{mid}/trust")
async def api_machine_trust(mid: str, _user: str = Depends(get_current_user)):
    return {"machine": await _call(mm.trust_machine, mid)}


@router.delete("/api/machines/{mid}")
async def api_machine_remove(mid: str, revoke: bool = False, _user: str = Depends(get_current_user)):
    await _call(mm.remove_machine, mid, revoke)
    return {"ok": True}


# --- Containere ---

@router.get("/api/machines/{mid}/containers")
async def api_machine_containers(mid: str, _user: str = Depends(get_current_user)):
    return {"containers": await _call(mm.list_containers, mid)}


@router.get("/api/machines/{mid}/containers/{name}/logs")
async def api_machine_container_logs(mid: str, name: str, tail: int = 200, _user: str = Depends(get_current_user)):
    return {"logs": await _call(mm.container_logs, mid, name, tail)}


@router.post("/api/machines/{mid}/containers/{name}/action")
async def api_machine_container_action(mid: str, name: str, body: ActionBody, _user: str = Depends(get_current_user)):
    await _call(mm.container_action, mid, name, body.action)
    return {"ok": True}


async def _open_terminal(fn, *args) -> dict[str, Any]:
    title, cmd = await _call(fn, *args)
    return {"session": await _call(lambda: create_session(preset="bash", title=title, custom_cmd=cmd))}


@router.post("/api/machines/{mid}/terminal")
async def api_machine_terminal(mid: str, body: MachineTerminalBody, _user: str = Depends(get_current_user)):
    return await _open_terminal(mm.terminal_command, mid, body.container)


# --- Testmaskiner ---

@router.get("/api/machines/{mid}/host")
async def api_machine_host(mid: str, _user: str = Depends(get_current_user)):
    info = await _call(vms.host_info, mid)
    systems = [{"id": k, **{f: s[f] for f in ("name", "family", "ram", "disk", "cpu")}} for k, s in vms.SYSTEMS.items()]
    names = {"da": "Dansk", "en": "Engelsk", "de": "Tysk", "sv": "Svensk", "nb": "Norsk"}
    return {**info, "systems": systems, "languages": [{"id": k, "name": names.get(k, v[0])} for k, v in vms.LANGUAGES.items()]}


@router.get("/api/machines/{mid}/vms")
async def api_vms(mid: str, _user: str = Depends(get_current_user)):
    return {"vms": await _call(vms.overview, mid)}


@router.post("/api/machines/{mid}/vms")
async def api_vm_create(mid: str, body: VmBody, _user: str = Depends(get_current_user)):
    return await _call(vms.create_vm, mid, body.model_dump())


@router.post("/api/machines/{mid}/vms/{name}/action")
async def api_vm_action(mid: str, name: str, body: ActionBody, _user: str = Depends(get_current_user)):
    await _call(vms.start_action, mid, name, body.action)
    return {"ok": True}


@router.get("/api/machines/{mid}/vms/{name}/login")
async def api_vm_login(mid: str, name: str, _user: str = Depends(get_current_user)):
    return await _call(vms.login, mid, name)


@router.post("/api/machines/{mid}/vms/{name}/terminal")
async def api_vm_terminal(mid: str, name: str, _user: str = Depends(get_current_user)):
    return await _open_terminal(vms.terminal_command, mid, name)


@router.post("/api/machines/{mid}/vms/{name}/type")
async def api_vm_type(mid: str, name: str, body: TypeBody, _user: str = Depends(get_current_user)):
    await _call(vms.type_text, mid, name, body.text)
    return {"ok": True}


@router.websocket("/ws/vm/{mid}/{name}")
async def ws_vm(websocket: WebSocket, mid: str, name: str):
    """Skærmen: rå VNC mellem siden og testmaskinens container."""
    if not await asyncio.to_thread(get_ws_user, websocket) or not _own_page(websocket.headers):
        await websocket.close(code=4401)
        return
    try:
        cmd = await asyncio.to_thread(vms.relay_command, mid, name, 5900)
    except (KeyError, ValueError, RuntimeError, OSError):
        await websocket.close(code=4404)
        return
    await websocket.accept(subprotocol="binary" if "binary" in websocket.scope.get("subprotocols", []) else None)
    proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL, start_new_session=True)

    async def to_browser() -> None:
        while chunk := await proc.stdout.read(65536):
            await websocket.send_bytes(chunk)

    async def from_browser() -> None:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes"):
                proc.stdin.write(message["bytes"])
                await proc.stdin.drain()

    tasks = [asyncio.create_task(to_browser()), asyncio.create_task(from_browser())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        proc.stdin.close()  # så stopper `nc` i containeren selv, også når den ligger på en anden maskine
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except asyncio.TimeoutError:
            await asyncio.to_thread(mm.kill_session, proc.pid)
        try:
            await websocket.close(code=1011, reason="Skærmen svarer ikke")
        except RuntimeError:
            pass  # siden er allerede lukket
