"""Overlevering mellem to udgaver af hubben, der kører samtidig under et skift.

Kun den aktive udgave tager imod nye kald og passer baggrundsopgaverne. Den gamle gør sine svar færdige imens.
Kald om en samtale, den gamle stadig svarer i, sendes videre til den over dens private socket.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from starlette.responses import JSONResponse

RUN_DIR = os.environ.get("AI_HUB_RUN_DIR", "/run/ai-hub")
RELAY_FLAG = "aihub_relay"  # sættes kun af den private socket, aldrig ud fra noget i selve kaldet

_active = True  # uden vagten (f.eks. i en prøve) er der kun én udgave, og den er altid aktiv
_resting = False  # containeren genstartes om lidt, så der begyndes ikke på noget nyt
_leaving = False
_old = ""
_client: httpx.AsyncClient | None = None
_refresh_at = 0.0
_refresh_result: bool | None = None
_refresh_lock: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None
_elsewhere: dict[str, dict[str, Any]] = {}  # samtaler, den gamle udgave stadig svarer i
_proofs = True  # kender den gamle udgave agenternes bevis (styring.py)
_behind: dict[str, int] = {}  # samtaler, hvor noget stadig arbejder i baggrunden hos den gamle, og hvor mange opgaver
GUEST = "x-aihub-guest"  # på den private socket: gæsten bag kaldet. Kun hubben selv sætter den
_CHAT = re.compile(r"^/api/(?:browser/)?chats/([^/]+)(/.*)?$")  # også fra udvidelsens panel
_PANEL = "/api/browser/"


def is_active() -> bool:
    return _active


def set_active(on: bool) -> None:
    global _active
    _active = on


def rest(on: bool) -> None:
    global _resting
    _resting = on


def leave() -> None:
    """Hubben lukker. Herfra må intet nyt gå i gang, og det kan ikke fortrydes: det ville blive dræbt om lidt."""
    global _leaving
    _leaving = True


def leaving() -> bool:
    return _leaving


def resting() -> bool:
    return _resting or _leaving


def runs_elsewhere() -> dict[str, dict[str, Any]]:
    return _elsewhere


def without_proof(chat_id: str) -> bool:
    """En agent, som en udgave fra før beviset satte i gang, må arbejde færdig uden. Kun så længe den udgave selv siger, at den er i gang."""
    return bool(_client) and not _proofs and (chat_id in _elsewhere or chat_id in _behind)


def behind_elsewhere() -> dict[str, int]:
    return {cid: many for cid, many in _behind.items() if many}


def behind() -> dict[str, int]:
    return _behind


def follow(old: str) -> None:
    """Begynder at sende kald videre til den udgave, der lige har sluppet."""
    global _old, _client, _elsewhere, _behind, _refresh_at, _refresh_result
    _old = old
    _elsewhere, _behind = {}, {}
    _refresh_at, _refresh_result = 0.0, None
    _client = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=old), base_url="http://hub", timeout=httpx.Timeout(10, read=None)) if old else None


def old_alive() -> bool:
    """Gør en ældre udgave stadig svar færdige?"""
    return _client is not None


def still_running() -> str:
    """En udgave, der stadig gør svar færdige, efter at den, der tog over fra den, er gået ned. Vagten nævner den ikke."""
    import socket

    for path in Path(RUN_DIR).glob("hub-*.sock"):
        if str(path) == os.environ.get("AI_HUB_PRIVATE_SOCKET"):
            continue
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1)
            try:
                s.connect(str(path))
                return str(path)
            except OSError:
                pass  # en fil, der er blevet tilbage
    return ""


def _get_refresh_lock() -> asyncio.Lock:
    global _refresh_lock
    loop = asyncio.get_running_loop()
    if _refresh_lock is None or _refresh_lock[0] is not loop:
        _refresh_lock = (loop, asyncio.Lock())
    return _refresh_lock[1]


async def refresh() -> bool | None:
    """Spørger den gamle, hvilke svar den er i gang med. False, når den er lukket. None, når den ikke svarer lige nu."""
    global _elsewhere, _behind, _client, _old, _proofs, _refresh_at, _refresh_result
    if not _client:
        return False
    lock = _get_refresh_lock()
    async with lock:
        if not _client:
            return False
        if time.monotonic() - _refresh_at < 0.25 and _refresh_result is not None:
            return _refresh_result
        try:
            res = await _client.get("/_handover/runs", timeout=5)
            got = res.json()
            _elsewhere, _behind = {r["chat_id"]: r for r in got["runs"]}, got.get("behind") or {}
            _proofs = bool(got.get("proofs"))
            _refresh_at, _refresh_result = time.monotonic(), True
            return True
        except httpx.ConnectError:
            _elsewhere, _behind, _client, _old = {}, {}, None, ""
            _refresh_at, _refresh_result = time.monotonic(), False
            return False
        except (httpx.HTTPError, ValueError, KeyError):
            _refresh_at, _refresh_result = time.monotonic(), None
            return None


async def first_answer(patience: float = 20) -> bool:
    """Venter, til den gamle har sagt, hvad den er i gang med. Ellers kunne to udgaver svare i samme samtale."""
    end = time.monotonic() + patience
    while await refresh() is None:
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.3)
    return True


async def watch() -> None:
    while await refresh() is not False:
        await asyncio.sleep(1)


async def send(chat_id: str, body: dict[str, Any], guest: str = "") -> AsyncGenerator[str, None]:
    """Sender en besked fra køen til den gamle udgave, der har samtalens agenter i gang. Giver ikke noget, når den er lukket."""
    await refresh()  # er agenterne lige blevet færdige, svarer denne udgave selv om lidt
    if not _client or chat_id not in _behind or chat_id in _elsewhere:
        return
    try:
        async with _client.stream("POST", f"/api/chats/{quote(chat_id)}/message", json=body, headers={GUEST: guest} if guest else None) as res:
            if res.status_code != 200:
                return
            async for line in res.aiter_lines():
                if line.startswith("data:"):
                    yield line
    except httpx.HTTPError as exc:  # beskeden har et nummer, så den bliver ikke læst to gange, når den sendes igen
        print(f"[AI-CLI-Hub] Den forrige udgave tog ikke imod beskeden: {exc!r}", flush=True)


async def taken(chat_id: str, message_id: str) -> None:
    """Beder den gamle tage en sendt besked ud af køen. Fra 4.27.1 har den selv gjort det."""
    if _client:
        try:
            await _client.delete(f"/api/chats/{quote(chat_id)}/queue/{quote(message_id)}")
        except httpx.HTTPError:
            pass  # beskeden er modtaget, så den bliver ikke læst igen


class _TooBig(Exception):
    pass


class Relay:
    """Yderst på den offentlige side. Alt andet end samtaler, der er i gang et andet sted, går lige igennem."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        found = _CHAT.match(scope.get("path", "")) if _client and scope["type"] == "http" else None
        if found and (found.group(1) in _elsewhere or found.group(1) in _behind):  # agenterne dør, hvis en ny Claude tager samtalen
            await refresh()  # er svaret lige blevet færdigt, klarer denne udgave selv resten
            if _client and (found.group(1) in _elsewhere or found.group(1) in _behind) and await self._allowed(scope):
                from app.main import UPLOAD_MB  # her er størrelsen ikke tjekket endnu, og alt, der læses, ligger i hukommelsen

                try:
                    body = await self._body(scope, receive, (UPLOAD_MB + 1) * 1024 * 1024)
                except _TooBig:
                    return await JSONResponse({"detail": f"Det sendte er større end {UPLOAD_MB} MB"}, status_code=413)(scope, receive, send)
                if body is None:
                    return
                try:
                    return await self._forward(scope, body, receive, send)
                except httpx.ConnectError:  # den gamle lukkede lige nu, så denne udgave svarer på det, der allerede er læst
                    receive = self._again(body, receive)
        await self.app(scope, receive, send)

    @staticmethod
    async def _allowed(scope: dict[str, Any]) -> bool:
        from fastapi import HTTPException, Request

        from app.auth import get_current_user, page_allowed
        if not page_allowed(scope):
            return False
        if scope["path"].startswith(_PANEL):  # udvidelsen har sin egen nøgle og ikke noget login
            from app import browser_link
            key = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1").partition(" ")[2].strip()
            return bool(await asyncio.to_thread(browser_link._by_key, key))
        try:
            await asyncio.to_thread(get_current_user, Request(scope))
            return True
        except HTTPException:
            return False  # den almindelige vej svarer med den rigtige fejl

    @staticmethod
    async def _body(scope: dict[str, Any], receive: Any, limit: int) -> bytes | None:
        said = dict(scope["headers"]).get(b"content-length", b"")
        if said.isdigit() and int(said) > limit:
            raise _TooBig
        body = bytearray()
        while (msg := await receive())["type"] != "http.disconnect":
            body += msg.get("body", b"")
            if len(body) > limit:
                raise _TooBig
            if not msg.get("more_body"):
                return bytes(body)
        return None

    @staticmethod
    def _again(body: bytes, receive: Any) -> Any:
        first = [{"type": "http.request", "body": body, "more_body": False}]

        async def read() -> dict[str, Any]:
            return first.pop() if first else await receive()
        return read

    async def _forward(self, scope: dict[str, Any], body: bytes, receive: Any, send: Any) -> None:
        if not _client:  # lukkede, mens beskeden blev læst
            raise httpx.ConnectError("den gamle udgave er lukket")
        own = (b"authorization", b"origin") if scope["path"].startswith(_PANEL) else ()  # den gamle ser selv efter nøglen, og panelet skal have lov at læse svaret
        keep = [(k, v) for k, v in scope["headers"] if k in (b"content-type", b"accept", *own)]
        if guest := scope.get("aihub_guest"):  # gæstefilteret har allerede tjekket kaldet og skåret det til
            keep.append((GUEST.encode(), guest["id"].encode()))
        url = quote(scope["path"], safe="/%:@") + (f"?{scope['query_string'].decode('latin-1')}" if scope.get("query_string") else "")
        req = _client.build_request(scope["method"], url, headers=keep, content=body)
        res = await _client.send(req, stream=True)

        async def pump() -> None:
            await send({"type": "http.response.start", "status": res.status_code,
                        "headers": [(k.lower(), v) for k, v in res.headers.raw if k.lower() not in (b"transfer-encoding", b"connection", b"content-encoding", b"content-length")]})
            async for part in res.aiter_bytes():
                await send({"type": "http.response.body", "body": part, "more_body": True})
            await send({"type": "http.response.body", "body": b""})

        async def gone() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        jobs = [asyncio.create_task(pump()), asyncio.create_task(gone())]
        try:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for job in done:
                job.result()
        finally:
            for job in jobs:
                job.cancel()
            await res.aclose()


class Private:
    """Den private socket: kun vagten og den nye udgave kan nå den. Derfor er kaldene allerede godkendt."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] == "/_handover/runs":
            from app import claude_live
            from app.chat_manager import get_active_runs_summary

            def working() -> dict[str, int]:
                return {**dict.fromkeys(claude_live.at_work(), 0), **{cid: len(tasks) for cid, tasks in claude_live.background().items()}}

            first = working()  # et svar kan blive færdigt imens. Samtalen må ikke se ledig ud, når dens agenter fortsætter
            runs = await asyncio.to_thread(get_active_runs_summary, False)
            data = json.dumps({"runs": runs, "behind": {**first, **working()}, "proofs": True}).encode()
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": data})
            return
        scope = {**scope, RELAY_FLAG: True}
        if gid := dict(scope.get("headers") or ()).get(GUEST.encode(), b"").decode():
            from app import guests
            scope[guests.SCOPE_KEY] = guests.known(gid)
        await self.app(scope, receive, send)


# --- Vagten ---

def ask(cmd: str, timeout: float = 240, **extra: Any) -> dict[str, Any]:
    """Taler med hubbens vagt. {} når hubben kører uden."""
    import socket

    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(f"{RUN_DIR}/control.sock")
        with s.makefile("rw", encoding="utf-8") as f:
            f.write(json.dumps({"cmd": cmd, **extra}) + "\n")
            f.flush()
            return dict(json.loads(f.readline()))
    except (OSError, ValueError):
        return {}
    finally:
        s.close()
