"""Reserve: en anden maskine holder en kopi af hubben klar og tager over, når denne er væk (install/reserve).

Kun én hub må køre ad gangen, for de har samme logins og samme Tailscale-adresse. Derfor spørger hubben her, før
noget som helst andet starter, om reserven er i gang. Er den det, venter hubben, til reserven har lukket og lagt det
nye tilbage i datamappen. `hold` kører, før resten af hubben er hentet ind, så intet når at læse de gamle filer.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
FILE = DATA_DIR / "reserve.json"
RUN = Path(os.environ.get("AI_HUB_RUN_DIR", "/run/ai-hub"))
NAME = os.environ.get("AI_HUB_RESERVE", "")  # sat, når det er reserven, der kører


def _default_unreachable_s() -> float:
    """Kun relevant, når der er en reserve: et kort udfald på nettet ved opstart må ikke give to hubber på samme tid."""
    try:
        return float(os.environ.get("AI_HUB_RESERVE_TRY_S", "").strip() or 25)
    except ValueError:
        return 25.0


UNREACHABLE_S = _default_unreachable_s()
SILENT_S = float(os.environ.get("AI_HUB_RESERVE_SILENT_S", "240"))
STUCK_S = 1800

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width"><meta http-equiv=refresh content=4><title>AI CLI Hub</title>
<style>body{font:17px/1.5 system-ui;background:#262624;color:#faf9f5;display:grid;place-content:center;min-height:90vh;margin:0;padding:24px;text-align:center}p{color:#b0ada2;margin:.4em 0}</style>
<h2>Hubben er på vej tilbage</h2><p>%s</p><p>Siden åbner selv.</p>"""


def config() -> dict[str, Any]:
    try:
        cfg = json.loads(FILE.read_text(encoding="utf-8"))
        return cfg if isinstance(cfg, dict) and cfg.get("url") and cfg.get("token") else {}
    except (OSError, ValueError):
        return {}


def call(path: str, post: bool = False, timeout: float = 4) -> dict[str, Any] | None:
    """None: reserven kan ikke nås."""
    cfg = config()
    if not cfg:
        return None
    req = urllib.request.Request(f"{cfg['url'].rstrip('/')}/{path}", method="POST" if post else "GET", headers={"Authorization": f"Bearer {cfg['token']}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = json.load(res)
            return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def telemetry() -> dict[str, Any]:
    """Kort status om reserve-kopien til driftshelbred uden at blokere længe."""
    cfg = config()
    if not cfg:
        return {
            "configured": False,
            "here": bool(NAME),
            "name": NAME or "",
            "mode": "off",
            "active": False,
            "reachable": False,
            "last_sync_at": 0,
            "sync_age_s": None,
            "clock_skew_s": None,
            "error": "",
        }
    now = time.time()
    skew_s: int | None = None
    state: dict[str, Any] | None = None
    req = urllib.request.Request(
        f"{cfg['url'].rstrip('/')}/state",
        method="GET",
        headers={"Authorization": f"Bearer {cfg['token']}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=2.5) as res:
            raw_date = res.headers.get("Date")
            if raw_date:
                with contextlib.suppress(TypeError, ValueError):
                    skew_s = int(round(parsedate_to_datetime(raw_date).timestamp() - time.time()))
            parsed = json.load(res)
            if isinstance(parsed, dict):
                state = parsed
    except (OSError, ValueError):
        state = None
    if state is None:
        return {
            "configured": True,
            "here": bool(NAME),
            "name": NAME or cfg.get("name") or "Reserven",
            "mode": "unknown",
            "active": False,
            "reachable": False,
            "last_sync_at": 0,
            "sync_age_s": None,
            "clock_skew_s": None,
            "error": "Reserven svarer ikke",
        }
    last_ok = int(state.get("last_ok") or 0)
    return {
        "configured": True,
        "here": bool(NAME),
        "name": NAME or state.get("name") or cfg.get("name") or "Reserven",
        "mode": str(state.get("mode") or ("active" if NAME else "standby")),
        "active": state.get("mode") == "active",
        "reachable": True,
        "last_sync_at": last_ok,
        "sync_age_s": max(0, int(now - last_ok)) if last_ok else None,
        "clock_skew_s": skew_s,
        "ready": str(state.get("ready") or ""),
        "step": str(state.get("step") or ""),
        "error": str(state.get("error") or ""),
    }


def _life() -> str:
    """Denne start af containeren. Efter en genstart er det en anden."""
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        return f"{boot} {Path('/proc/1/stat').read_text().rsplit(')', 1)[1].split()[19]}"
    except (OSError, IndexError):
        return ""


def _cleared() -> bool:
    try:
        return bool(_life()) and (RUN / "reserve-ok").read_text() == _life()
    except OSError:
        return False


def _clear() -> None:
    try:
        (RUN / "reserve-ok").write_text(_life())
    except OSError:
        pass


def _another_runs() -> bool:
    """Under en opdatering kører den forrige udgave stadig, og så er hubben allerede hjemme."""
    for path in RUN.glob("hub-*.sock"):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1)
            try:
                s.connect(str(path))
                return True
            except OSError:
                pass
    return False


async def hold(link: socket.socket, listen: int) -> bool:
    """Venter på reserven, hvis den er i gang. Sandt: vagten har allerede fået at vide, at hubben er klar og aktiv."""
    if NAME or not config() or _cleared() or _another_runs():
        return False
    end = time.monotonic() + UNREACHABLE_S
    while (state := await asyncio.to_thread(call, "state")) is None and time.monotonic() < end:
        await asyncio.sleep(1)
    if not state or state.get("mode") != "active":
        _clear()
        return False
    print(f"[AI-CLI-Hub] {state.get('name')} er i gang. Venter på at få det nye tilbage.", flush=True)

    def tell(event: str) -> None:
        link.sendall((json.dumps({"event": event}) + "\n").encode())

    # Vagten har kort tålmodighed, så den får besked med det samme. Indtil videre viser porten kun en ventebesked.
    link.setblocking(True)
    tell("ready")
    reader, writer = await asyncio.open_connection(sock=link.dup())
    step = ""

    async def page(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(r.readline(), 5)
            while (await asyncio.wait_for(r.readline(), 5)).strip():
                pass
            if b"/api/" in head:
                kind, body = "application/json", json.dumps({"ok": False, "reserve": True, "detail": "Hubben er på vej tilbage"}).encode()
            else:
                kind, body = "text/html; charset=utf-8", (PAGE % (step or "Henter det nye fra reserven")).encode()
            w.write(f"HTTP/1.1 503 Service Unavailable\r\nContent-Type: {kind}\r\nRetry-After: 4\r\nCache-Control: no-store\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
            await w.drain()
        except (OSError, asyncio.TimeoutError, ValueError):
            pass
        finally:
            w.close()

    async def orders() -> None:
        nonlocal door
        while line := await reader.readline():
            cmd = json.loads(line).get("cmd")
            if cmd == "activate":
                door = await asyncio.start_server(page, sock=socket.socket(fileno=os.dup(listen)))
                tell("active")
            elif cmd == "stop":
                break
        os._exit(0)

    door: asyncio.Server | None = None
    listening = asyncio.create_task(orders())
    seen = began = time.monotonic()
    while True:
        state = await asyncio.to_thread(call, "handback", True)
        now = time.monotonic()
        if state:
            seen, step = now, str(state.get("step") or "")
            if state.get("mode") != "active":
                break
        if now - seen > SILENT_S or now - began > STUCK_S + 900:
            print("[AI-CLI-Hub] Reserven svarer ikke mere. Hubben starter uden det nyeste.", flush=True)
            break
        await asyncio.sleep(2)
    while door is None:
        await asyncio.sleep(0.1)
    # Læseren må ikke nå at tage beskeder, som resten af hubben skal have.
    listening.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await listening
    door.close()
    with contextlib.suppress(asyncio.TimeoutError):  # en browser, der hænger, må ikke holde hubben tilbage
        await asyncio.wait_for(door.wait_closed(), 6)
    writer.transport.pause_reading()
    writer.transport.abort()
    _clear()
    print("[AI-CLI-Hub] Det nye er hentet hjem. Hubben starter.", flush=True)
    return True
