from __future__ import annotations

import asyncio
import base64
import json
import secrets
import time
from typing import Any

from fastapi import WebSocket

from app.auth import validate_token
from app.chat_manager import save_upload


class CompanionClient:
    def __init__(self, cid: str, ws: WebSocket, info: dict[str, Any], session: str | None = None):
        self.id = cid
        self.session = session  # login-cookien, hvis pc'en er logget ind med en
        self.ws = ws
        self.name = str(info.get("hostname") or "Desktop PC")
        self.platform = str(info.get("platform") or "unknown")
        self.control_enabled = bool(info.get("control_enabled", True))
        self.connected_at = int(time.time())
        self.pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "platform": self.platform,
            "control_enabled": self.control_enabled,
            "connected_at": self.connected_at,
        }


_CLIENTS: dict[str, CompanionClient] = {}


def register_companion(ws: WebSocket, info: dict[str, Any], session: str | None = None) -> CompanionClient:
    cid = secrets.token_hex(4)
    client = CompanionClient(cid, ws, info, session)
    _CLIENTS[cid] = client
    return client


def unregister_companion(cid: str) -> None:
    c = _CLIENTS.pop(cid, None)
    if c:
        for fut in c.pending.values():
            if not fut.done():
                fut.set_exception(RuntimeError("Desktop-forbindelsen blev lukket"))


async def close_logged_out() -> None:
    """Lukker forbindelsen til de pc'er, hvis login er trukket tilbage."""
    gone = [c for c in _CLIENTS.values() if c.session and not validate_token(c.session)]
    for client in gone:
        unregister_companion(client.id)
    # En pc, der ikke svarer, må ikke holde "Log ud" tilbage.
    await asyncio.gather(*(asyncio.wait_for(c.ws.close(code=4401), 2) for c in gone), return_exceptions=True)


def list_companions() -> list[dict[str, Any]]:
    return [c.to_dict() for c in _CLIENTS.values()]


def handle_companion_message(cid: str, msg: dict[str, Any]) -> None:
    client = _CLIENTS.get(cid)
    if not client:
        return
    mtype = msg.get("type")
    if mtype == "status":
        if "control_enabled" in msg:
            client.control_enabled = bool(msg["control_enabled"])
    elif mtype == "response":
        req_id = msg.get("req_id")
        fut = client.pending.pop(req_id, None)
        if fut and not fut.done():
            fut.set_result(msg)


async def send_companion_command(cid: str, action: str, payload: dict[str, Any] | None = None, timeout: float = 25.0) -> dict[str, Any]:
    client = _CLIENTS.get(cid)
    if not client:
        # Hvis "default" eller første tilsluttede ønskes
        if cid == "auto" and _CLIENTS:
            client = next(iter(_CLIENTS.values()))
        else:
            raise ValueError("Ingen tilsluttet Desktop-app fundet")

    if not client.control_enabled and action != "ping":
        raise PermissionError("Lokal PC-kontrol er slået FRA i Desktop-appen")

    req_id = secrets.token_hex(6)
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[dict[str, Any]] = loop.create_future()
    client.pending[req_id] = fut

    try:
        await client.ws.send_text(json.dumps({"type": "command", "req_id": req_id, "action": action, "payload": payload or {}, "timeout_s": timeout}))
        return await asyncio.wait_for(fut, timeout=timeout)
    except asyncio.TimeoutError:
        client.pending.pop(req_id, None)
        raise TimeoutError(f"Timeout ved '{action}' på {client.name}")


async def capture_companion_screenshot(cid: str, chat_id: str) -> dict[str, Any]:
    resp = await send_companion_command(cid, "screenshot", {}, timeout=15.0)
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error") or "Skærmbillede fejlede")
    b64 = resp.get("data_base64") or ""
    raw = base64.b64decode(b64)
    return save_upload(chat_id, f"pc_screen_{int(time.time())}.png", raw)
