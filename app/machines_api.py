"""Ruterne til siden Maskiner: maskiner, containere, testmaskiner og deres skærm."""
from __future__ import annotations

import asyncio
import signal
import subprocess
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import machines_manager as mm
from app import container_looks, fleetdeck, handover, test_setup, vms
from app.auth import get_current_user, get_ws_user, open_line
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


class LookBody(BaseModel):
    text: str | None = Field(None, max_length=500)
    icon: str | None = Field(None, max_length=1_400_000, repr=False)  # base64, og tom sætter det tilbage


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


class VmPatch(BaseModel):
    idle: int | None  # None: som de andre


class InstallBody(BaseModel):
    family: str
    use_local: bool = False  # brugeren har sagt ja til, at hubben må styre den server, den selv kører på


class IdleBody(BaseModel):
    idle: int


class TypeBody(BaseModel):
    text: str = Field(max_length=5000, repr=False)


class VmUsbConnectBody(BaseModel):
    port: str = ""
    force: bool = False
    address: str = ""
    busid: str = ""


class VmUsbDisconnectBody(BaseModel):
    port: str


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


async def turn_off_unused() -> None:
    """Testmaskiner, ingen bruger, slukker af sig selv."""
    turn = 0
    while True:
        await asyncio.sleep(10)
        if not handover.is_active() or handover.resting():
            continue
        turn = (turn + 1) % 6
        try:
            await asyncio.to_thread(vms.start_ordered)
            if not turn:
                await asyncio.to_thread(vms.turn_off_unused)
        except Exception as exc:
            print(f"[AI-CLI-Hub] Testmaskiner: {exc}", flush=True)


# --- Maskiner ---

@router.get("/api/machines")
async def api_machines(_user: str = Depends(get_current_user)):
    return await _call(mm.overview)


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


@router.get("/api/machines/{mid}/fleet")
async def api_machine_fleet(mid: str, _user: str = Depends(get_current_user)):
    def load() -> dict[str, Any]:
        machine = mm._get(mid)
        if not mm.is_fleetdeck(machine):
            raise ValueError("Maskinen er ikke en FleetDeck-server")
        return fleetdeck.overview(machine)

    return await _call(load)


@router.delete("/api/machines/{mid}")
async def api_machine_remove(mid: str, revoke: bool = False, _user: str = Depends(get_current_user)):
    await _call(mm.remove_machine, mid, revoke)
    return {"ok": True}


# --- Containere ---

@router.get("/api/machines/{mid}/containers")
async def api_machine_containers(mid: str, _user: str = Depends(get_current_user)):
    return {"containers": container_looks.dress(mid, await _call(mm.list_containers, mid))}


@router.get("/api/container-icons/{icon}")
async def api_container_icon(icon: str, _user: str = Depends(get_current_user)):
    file = await asyncio.to_thread(container_looks.picture, icon)
    if not file:
        raise HTTPException(status_code=404, detail="Der er intet ikon")
    return FileResponse(file, headers={"Cache-Control": "private, max-age=604800", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.put("/api/machines/{mid}/containers/{name}/look")
async def api_machine_container_look(mid: str, name: str, body: LookBody, _user: str = Depends(get_current_user)):
    await _call(container_looks.save, mid, name, body.text, body.icon)
    return {"ok": True}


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


@router.get("/api/test-setup")
async def api_test_setup(_user: str = Depends(get_current_user)):
    return await _call(test_setup.offer)


@router.post("/api/test-setup")
async def api_test_setup_install(body: InstallBody, _user: str = Depends(get_current_user)):
    return await _call(test_setup.install, body.family, "da", body.use_local)


@router.get("/api/vm-idle")
async def api_vm_idle(_user: str = Depends(get_current_user)):
    return {"idle": await _call(vms.common_idle)}


@router.put("/api/vm-idle")
async def api_vm_idle_set(body: IdleBody, _user: str = Depends(get_current_user)):
    await _call(vms.set_common_idle, body.idle)
    return {"ok": True}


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


@router.patch("/api/machines/{mid}/vms/{name}")
async def api_vm_update(mid: str, name: str, body: VmPatch, _user: str = Depends(get_current_user)):
    await _call(vms.set_idle, mid, name, body.idle)
    return {"ok": True}


@router.get("/api/machines/{mid}/vms/{name}/login")
async def api_vm_login(mid: str, name: str, _user: str = Depends(get_current_user)):
    return await _call(vms.login, mid, name)


@router.post("/api/machines/{mid}/vms/{name}/terminal")
async def api_vm_terminal(mid: str, name: str, _user: str = Depends(get_current_user)):
    return await _open_terminal(vms.terminal_command, mid, name)


@router.post("/api/machines/{mid}/vms/{name}/type")
async def api_vm_type(mid: str, name: str, body: TypeBody, _user: str = Depends(get_current_user)):
    def write() -> None:
        with vms.Use(mid, name):
            vms.type_text(mid, name, body.text)

    await _call(write)
    return {"ok": True}


@router.get("/api/machines/{mid}/vms/{name}/usb")
async def api_vm_usb(mid: str, name: str, address: str = "", _user: str = Depends(get_current_user)):
    return await _call(vms.vm_usb_devices, mid, name, address)


@router.post("/api/machines/{mid}/vms/{name}/usb/connect")
async def api_vm_usb_connect(mid: str, name: str, body: VmUsbConnectBody, _user: str = Depends(get_current_user)):
    def connect() -> dict[str, Any]:
        if body.address and body.busid:
            if vms._vm(mid, name).get("state") != "running":  # ellers bliver enheden hængende på serveren
                raise ValueError("Start testmaskinen først")
            dev = vms.remote_usb_attach(mid, body.address, body.busid)
            port = dev["port"]
        elif body.port:
            port = body.port
            dev = None
        else:
            raise ValueError("Angiv USB-port eller fjernadresse og busid")
        with vms.Use(mid, name):
            vms.usb_connect(mid, name, port, on=True, force=body.force)
        return {"ok": True, "port": port, **({"device": dev} if dev else {})}

    return await _call(connect)


@router.post("/api/machines/{mid}/vms/{name}/usb/disconnect")
async def api_vm_usb_disconnect(mid: str, name: str, body: VmUsbDisconnectBody, _user: str = Depends(get_current_user)):
    await _call(vms.usb_disconnect, mid, name, body.port)
    return {"ok": True}


@router.websocket("/ws/vm/{mid}/{name}")
async def ws_vm(websocket: WebSocket, mid: str, name: str, idle: int = 0):
    """`idle`: sekunder, siden nogen rørte skærmen. En skærm, der forbinder igen af sig selv, starter ikke forfra."""
    """Skærmen: rå VNC mellem siden og testmaskinens container."""
    with open_line(websocket) as gone:
        if not await asyncio.to_thread(get_ws_user, websocket):
            await websocket.close(code=4401)
            return
        try:
            cmd = await asyncio.to_thread(vms.relay_command, mid, name, 5900)
            use = await asyncio.to_thread(vms.Use, mid, name, idle > vms.FORGOTTEN)
        except (KeyError, ValueError, RuntimeError, OSError):
            await websocket.close(code=4404)
            return
        with use:
            await _screen(websocket, cmd, use, max(0, idle), gone)


async def _screen(websocket: WebSocket, cmd: list[str], use: vms.Use, idle: int, gone: asyncio.Event) -> None:
    await websocket.accept(subprotocol="binary" if "binary" in websocket.scope.get("subprotocols", []) else None)
    proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL, start_new_session=True)

    touched = time.monotonic() - idle

    async def forget() -> None:
        while True:  # en skærm, der bare står åben, må ikke holde maskinen tændt i dagevis
            await asyncio.sleep(60)
            if time.monotonic() - touched > vms.FORGOTTEN:
                use.rest()

    async def to_browser() -> None:
        while chunk := await proc.stdout.read(65536):
            await websocket.send_bytes(chunk)

    async def from_browser() -> None:
        nonlocal touched
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes"):
                # 4, 5 og 255: tast og mus. Resten sender siden selv for at få billedet.
                if message["bytes"][0] in (4, 5, 255) and time.monotonic() - touched > 20:
                    touched = time.monotonic()
                    use.touch()
                proc.stdin.write(message["bytes"])
                await proc.stdin.drain()

    tasks = [asyncio.create_task(job()) for job in (to_browser, from_browser, forget, gone.wait)]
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
                await asyncio.wait_for(proc.wait(), 3)
            except asyncio.TimeoutError:
                await asyncio.to_thread(mm.kill_session, proc.pid, signal.SIGKILL)
                await proc.wait()
        try:
            await websocket.close(code=4401 if gone.is_set() else 1011, reason="Der er logget ud" if gone.is_set() else "Skærmen svarer ikke")
        except RuntimeError:
            pass  # siden er allerede lukket
