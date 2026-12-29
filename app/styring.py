"""Styring af brugerens computer og browser: hvem må, hvad er i gang, og Stop.

Pc-programmet passes af companion_manager.py, browseren af browser_link.py og USB-enheder af usb_link.py. Her samles de til siden, og her kommer agenternes kommandoer `pc` og `usb` ind (pc.py og usb.py).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import secrets
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app import companion_manager as pcs
from app import guests, handover, usb_link
from app.auth import get_current_user, is_direct_local
from app.chat_manager import DATA_DIR, load_chat
from app.companion_manager import Refused

try:
    from app import browser_link
except ImportError:  # kommer med udvidelsen til browseren
    browser_link = None  # type: ignore[assignment]

router = APIRouter()
COMMANDS = ("pc", "usb", "browser", "udbyder", "maskine", "proeverum", "testmaskine", "husk")


def _parts() -> list[Any]:
    return [part for part in (pcs, usb_link, browser_link) if part]


# --- Hvem spørger ---

# Agenten får et bevis med i sit miljø, som kun gælder dens egen samtale. Navnet er uden "key" og "token", for den slags fjerner Codex fra miljøet.
PROOF = "AI_HUB_PROOF"
NOT_YOURS = "Kommandoen virker kun i den samtale, du selv arbejder i. Er hubben lige blevet opdateret, så virker den igen i dit næste svar"
_secret = b""
_secret_lock = threading.Lock()


def _own_secret() -> bytes:
    """Ligger i /data, så en ny udgave af hubben også kender de agenter, den forrige satte i gang."""
    global _secret
    with _secret_lock:
        if not _secret:
            path = DATA_DIR / "agent-bevis"
            try:
                _secret = path.read_bytes()
            except OSError:
                pass
            if len(_secret) != 32:
                _secret = secrets.token_bytes(32)
                tmp = path.with_name(f".agent-bevis.{secrets.token_hex(4)}")
                try:
                    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                        f.write(_secret)
                    tmp.replace(path)
                except OSError as exc:  # så gælder den kun, til hubben genstartes
                    print(f"[AI-CLI-Hub] Agenternes bevis kunne ikke gemmes: {exc}", flush=True)
        return _secret


def proof_for(chat_id: str) -> str:
    return hmac.new(_own_secret(), chat_id.encode(), hashlib.sha256).hexdigest()


def is_from(request: Request, chat_id: str) -> bool:
    """Kommer kaldet fra en agent i netop den samtale, den selv skriver?"""
    proof = request.headers.get("x-ai-hub-proof") or ""
    if not proof:
        return handover.without_proof(chat_id)
    return hmac.compare_digest(proof.encode(), proof_for(chat_id).encode())


async def from_agent(request: Request, chat_id: str) -> bool:
    """Kommer kaldet indefra? Et rigtigt bevis er nok, for det kender kun hubben og dens agenter.

    Ellers skal Tailscale spørges, og den kan være så længe om at svare på en travl server, at det blev et nej."""
    client = request.client.host if request.client else ""
    local = client in ("127.0.0.1", "::1") and not any(
        request.headers.get(h)
        for h in ("x-forwarded-for", "x-real-ip", "forwarded", "x-forwarded-host", "tailscale-user-login", "sec-fetch-site")
    )
    if local and (request.headers.get("x-ai-hub-proof") or "") and is_from(request, chat_id):
        return True  # et bevis fra en anden maskine må ikke være nok
    return await asyncio.to_thread(is_direct_local, request)


# --- Hvem må ---

def chat_for(chat_id: str) -> dict[str, Any]:
    """Den samtale, et ja skal gælde for. Rejser Refused, når den ikke må styre noget."""
    chat = load_chat(chat_id) if chat_id else None
    # En agent på et hold har sin egen skjulte samtale, men det er den, brugeren kan se, der spørges for
    if chat and chat.get("part_of"):
        chat = load_chat(chat["part_of"])
    if not chat or chat.get("deleted"):
        raise Refused("chat", "Samtalen findes ikke. Kommandoen virker kun for en agent, der arbejder i en samtale i hubben")
    # Listen over gæster glemmer de ældste, men beskederne husker selv, hvem der skrev dem
    if chat.get("guest") or guests.has_been_in(chat["id"]) or any(m.get("guest") for m in chat.get("messages") or []):
        raise Refused("guest", "En gæst har været med i denne samtale, så den kan ikke styre brugerens computer eller browser. Brugeren kan starte en ny samtale")
    return chat


async def guest_came(chat_id: str) -> None:
    """En gæst skriver i samtalen. Så stopper styringen med det samme."""
    for part in _parts():
        for item in part.control_state():
            if item["chat"] == chat_id:
                await part.stop_control(item["id"])


def connected() -> dict[str, bool]:
    """Om der er noget at styre lige nu, så agenterne kun hører om det, når det kan bruges."""
    link = getattr(browser_link, "connected", None)
    return {"pc": pcs.connected(), "usb": usb_link.connected(), "browser": bool(link and link())}


# --- Til siden ---

def _only_owner(request: Request, user: str = Depends(get_current_user)) -> str:
    if guests.current(request):
        raise HTTPException(status_code=403, detail="Kun hubbens ejer")
    return user


@router.get("/api/styring")
def state(_user: str = Depends(_only_owner)):
    active = [item for part in _parts() for item in part.control_state()]
    for item in active:
        item["title"] = (load_chat(item["chat"]) or {}).get("title") or ""
    return {"active": active, "devices": pcs.list_companions(), "usb": usb_link.list_computers()}


@router.post("/api/styring/{cid}/stop")
async def stop(cid: str, _user: str = Depends(_only_owner)):
    for part in _parts():
        if any(item["id"] == cid for item in part.control_state()):
            await part.stop_control(cid)
    return {"ok": True}  # også når den lige er stoppet et andet sted


# --- Til agenterne: kommandoerne pc og usb ---

async def _agent(request: Request, body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Den samtale, agenten selv arbejder i, og den, der spørges for. Kun agenternes egne processer kommer igennem."""
    own = str(body.get("chat") or "")
    # En side i en browser inde i hubben sender altid Origin med
    if request.headers.get("origin") or guests.current(request) or not await from_agent(request, own):
        raise HTTPException(status_code=403, detail="Kun for agenter i hubben")
    if not is_from(request, own):
        raise Refused("chat", NOT_YOURS)
    return own, await asyncio.to_thread(chat_for, own)


@router.post("/api/styring/usb")
async def use_usb(request: Request, body: dict[str, Any]):
    args = body.get("args") if isinstance(body.get("args"), dict) else {}
    try:
        own, chat = await _agent(request, body)
        return await usb_link.run(chat["id"], str(chat.get("title") or ""), str(body.get("action") or ""), args, lambda: chat_for(own))
    except Refused as exc:
        return {"error": str(exc), "why": exc.code}
    except (TypeError, ValueError):
        return {"error": "Kommandoen er ikke skrevet rigtigt. Se: usb help", "why": "args"}


def _num(args: dict[str, Any], *names: str) -> dict[str, float]:
    out = {}
    for name in names:
        value = args.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 100000:
            raise Refused("args", "Koordinaterne skal være tal i det seneste billede")
        out[name] = value
    return out


def _payload(action: str, args: dict[str, Any]) -> tuple[dict[str, Any], float]:
    """Kun det, programmet skal have, og hvor længe der ventes på svar."""
    if action == "click":
        return {**_num(args, "x", "y"), "button": str(args.get("button") or "left"), "double": args.get("double") is True}, 40
    if action == "move":
        return _num(args, "x", "y"), 40
    if action == "drag":
        return _num(args, "x", "y", "to_x", "to_y"), 40
    if action == "scroll":
        direction = str(args.get("direction") or "")
        if direction not in ("up", "down", "left", "right"):
            raise Refused("args", "Retningen skal være up, down, left eller right")
        steps = max(1, min(100, int(args.get("steps") or 5)))
        return {**_num(args, "x", "y"), "direction": direction, "steps": steps}, 40
    if action == "type":
        text = str(args.get("text") or "")
        if len(text) > 10_000:
            raise Refused("args", "Teksten er for lang (højst 10000 tegn)")
        return {"text": text}, 180
    if action == "key":
        times = max(1, min(50, int(args.get("times") or 1)))
        return {"keys": str(args.get("keys") or "")[:60], "times": times}, 40
    if action == "open":
        return {"target": str(args.get("target") or "")[:2000]}, 60
    if action == "run":
        seconds = max(1, min(280, int(args.get("seconds") or 60)))
        return {"command": str(args.get("command") or ""), "seconds": seconds, "wait_s": pcs.ASK_S}, pcs.ASK_S + seconds + 15
    if action == "confirm":
        return {"text": str(args.get("text") or ""), "wait_s": pcs.ASK_S}, pcs.ASK_S + 8
    raise Refused("args", "Kommandoen kendes ikke. Se: pc help")


@router.post("/api/styring/pc")
async def use_pc(request: Request, body: dict[str, Any]):
    action = str(body.get("action") or "")
    args = body.get("args") if isinstance(body.get("args"), dict) else {}
    try:
        own, chat = await _agent(request, body)
        cid = chat["id"]
        if action == "list":
            mine = next((c["id"] for c in pcs.control_state() if c["chat"] == cid), "")
            return {"devices": [{**d, "mine": d["id"] == mine} for d in pcs.list_companions()]}
        if action == "state":
            return {"paused": pcs.paused(cid)}
        if action == "stop":
            await pcs.let_go(cid)
            return {}
        if action == "ask":
            text = str(args.get("text") or "").strip()
            if text and pcs.paused(cid) is not None:  # der styres allerede, så det er et spørgsmål om et enkelt skridt
                await pcs.command(cid, *_with("confirm", {"text": text}))
                return {"confirmed": True}
            return await pcs.ask(cid, str(chat.get("title") or ""), text, lambda: chat_for(own))
        if action == "screenshot":
            payload: dict[str, Any] = {"screen": max(1, min(16, int(args.get("screen") or 1)))}
            if args.get("zoom") is not None:
                zoom = [float(n) for n in args["zoom"]]
                if len(zoom) != 4 or zoom[0] < 0 or zoom[1] < 0 or zoom[2] <= 0 or zoom[3] <= 0:
                    raise Refused("args", "Udsnit skal have 4 tal: x y bredde højde (bredde og højde > 0)")
                payload["zoom"] = zoom
            return await pcs.screenshot(cid, own, payload)
        reply = await pcs.command(cid, *_with(action, args))
        return {k: reply[k] for k in ("code", "output") if k in reply}
    except Refused as exc:
        return {"error": str(exc), "why": exc.code}
    except (TypeError, ValueError):
        return {"error": "Kommandoen er ikke skrevet rigtigt. Se: pc help", "why": "args"}


def _with(action: str, args: dict[str, Any]) -> tuple[str, dict[str, Any], float]:
    payload, timeout = _payload(action, args)
    return action, payload, timeout


def offer_commands() -> None:
    """En opdatering uden nyt Docker-billede kan ikke lægge kommandoerne i /usr/local/bin, så indtil da ligger de i agenternes egen mappe."""
    for name in COMMANDS:
        source, own = Path(__file__).resolve().parent.parent / "bin" / name, Path(os.environ.get("HOME", "/home/aihub")) / ".local/bin" / name
        if not source.is_file():
            continue
        code = source.read_bytes()
        ours = own.is_file() and b"AI_HUB_RUN_DIR" in own.read_bytes()
        img = Path("/usr/local/bin", name)
        if img.is_file() and img.read_bytes() == code:
            if ours:
                own.unlink()
        elif (ours and own.read_bytes() != code) or not own.exists():  # en fil med samme navn, som brugeren selv har lagt der, får lov at være
            own.parent.mkdir(parents=True, exist_ok=True)
            tmp = own.with_name(f".{name}.ny")
            tmp.write_bytes(code)
            tmp.chmod(0o755)
            tmp.replace(own)
