"""Kører én udgave af hubben under vagten (supervisor.py). Se handover.py for selve overleveringen."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
from typing import Any

from app import ram_guard, reserve

ram_guard.supervised = True
ram_guard.few_arenas()  # før der er tråde, og før noget tungt bliver hentet

import uvicorn  # noqa: E402

from app import handover  # noqa: E402

CTL = int(os.environ["AI_HUB_CONTROL_FD"])
LISTEN = int(os.environ["AI_HUB_LISTEN_FD"])
for _fd in (CTL, LISTEN):  # terminaler og agenter må ikke arve porten
    os.set_inheritable(_fd, False)


class Server(uvicorn.Server):
    """uvicorn uden egne signaler. Vagten bestemmer, hvornår der åbnes og lukkes."""

    async def open(self, sock: socket.socket) -> None:
        if not self.config.loaded:
            self.config.load()
        self.lifespan = self.config.lifespan_class(self.config)
        self.sock = sock
        await self.startup(sockets=[sock])
        self.ticker = asyncio.create_task(self.main_loop())

    def close_door(self) -> None:
        """Ingen nye forbindelser. Svar, der er i gang, får lov at blive færdige, og terminaler forbinder selv igen."""
        for server in self.servers:
            server.close()
        self.sock.close()
        for conn in list(self.server_state.connections):
            conn.shutdown()

    @property
    def busy(self) -> bool:
        return bool(self.server_state.tasks)


def _config(app: Any) -> uvicorn.Config:
    return uvicorn.Config(app, lifespan="off", proxy_headers=False, log_level="info", backlog=2048)


class Hub:
    def __init__(self) -> None:
        from app import main
        self.main = main
        self.public: Server | None = None
        self.closed: list[Server] = []
        self.link = socket.socket(fileno=CTL)
        self.started = False
        self.draining = False
        self.tasks: set[asyncio.Task[Any]] = set()

    def tell(self, event: str, **extra: Any) -> None:
        self.link.sendall((json.dumps({"event": event, **extra}) + "\n").encode())

    def spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def run(self, held: bool = False) -> None:
        """held: vagten har allerede fået at vide, at hubben er i gang, mens der blev ventet på reserven."""
        self.link.setblocking(True)
        path = os.environ["AI_HUB_PRIVATE_SOCKET"]
        inner = socket.socket(socket.AF_UNIX)
        mask = os.umask(0o177)
        try:
            inner.bind(path)
        finally:
            os.umask(mask)
        inner.listen(256)
        await asyncio.to_thread(self.main.prepare)
        self.private = Server(_config(handover.Private(self.main.app)))
        await self.private.open(inner)
        handover.set_active(False)
        if held:
            await self.activate("", already_active=True)
        else:
            self.tell("ready")
        reader = await asyncio.open_connection(sock=self.link.dup())
        while line := await reader[0].readline():
            msg = json.loads(line)
            if msg["cmd"] == "activate":
                await self.activate(msg.get("old") or "")
            elif msg["cmd"] == "retire":
                await self.retire(bool(msg.get("force")))
            elif msg["cmd"] == "drain":
                self.spawn(self.drain())
            elif msg["cmd"] == "stop":
                break
        # Vagten vil lukke, eller den er væk.
        await self.stop()

    async def activate(self, old: str, already_active: bool = False) -> None:
        handover.follow(old or await asyncio.to_thread(handover.still_running))
        known = await handover.first_answer()
        if not known and old:
            self.tell("failed", error="den gamle version svarede ikke på, hvilke svar den er i gang med")
            return
        self.main.prefs._cache = None  # en anden udgave kan have gemt valg, siden denne sidst var den aktive
        if known:  # ellers kan den gamle være midt i et af svarene. watch_old tager dem, når den er lukket
            await asyncio.to_thread(self.main.save_interrupted)
        self.spawn(self.watch_old())
        handover.set_active(True)
        self.public = Server(_config(handover.Relay(self.main.app)))
        await self.public.open(socket.socket(fileno=os.dup(LISTEN)))
        if not already_active:
            self.tell("active")
        if not self.started:
            self.started = True
            self.spawn(self.main.start_background(first=os.environ.get("AI_HUB_FIRST_START") == "1"))

    async def watch_old(self) -> None:
        await handover.watch()
        if not handover.is_active():  # opdateringen blev fortrudt, så det er den anden, der passer samtalerne
            return
        await asyncio.to_thread(self.main.save_interrupted)  # hvis den gik ned midt i et svar
        await asyncio.to_thread(self.main.raad.tidy)

    async def retire(self, force: bool = False) -> None:
        """force: opdateringen bliver fortrudt. Det, der ikke kan gives videre, gøres færdigt her (drain)."""
        busy = "" if force else await asyncio.to_thread(self.main.busy_with)
        if busy:
            self.tell("busy", what=busy)
            return
        # Er en agent ved at blive startet eller stoppet, skal det være gjort færdigt, før den nye tager over.
        await asyncio.to_thread(self.main.release_agents)
        await self.main.usb_link.hand_over()
        if self.public:
            self.public.close_door()
            self.closed.append(self.public)
            self.public = None
        self.main.push.hang_up()
        try:
            await self.main.browser_link.notify_restarting()
        except Exception as exc:
            print(f"[AI-CLI-Hub] Browserne fik ikke besked om skiftet: {exc!r}", flush=True)
        self.spawn(self.main.claude_live.close_idle())
        try:
            self.main.voice_worker.close()
        except Exception:
            pass
        try:
            self.main.speech._reader.stop()
        except Exception:
            pass
        self.tell("retired")

    async def drain(self) -> None:
        """Bliver, til alle svar er færdige."""
        self.draining = True
        quiet = 0
        while quiet < 3:
            try:
                idle = not self.main.has_runs() and not self.main.busy_with() and not self.private.busy and not any(s.busy for s in self.closed)
            except Exception as exc:  # et svar må aldrig gå tabt på grund af en fejl her
                print(f"[AI-CLI-Hub] Kan ikke se, om alle svar er færdige: {exc!r}", flush=True)
                idle = False
            quiet = quiet + 1 if idle else 0
            await asyncio.sleep(1)
        os._exit(0)  # agenterne kører i tmux og røres ikke

    async def stop(self) -> None:
        if self.public:
            self.public.close_door()
        try:
            self.main.voice_worker.close()
        except Exception:
            pass
        try:
            self.main.speech._reader.stop()
        except Exception:
            pass
        if handover.is_active():
            await self.main.stop_everything()
        else:
            await self.main.stop_runs()
        os._exit(0)


async def _main() -> None:
    link = socket.socket(fileno=os.dup(CTL))
    held = await reserve.hold(link, LISTEN)
    link.close()
    try:
        hub = Hub()
    except BaseException as exc:
        socket.socket(fileno=CTL).sendall((json.dumps({"event": "failed", "error": f"{type(exc).__name__}: {exc}"[:400]}) + "\n").encode())
        raise
    await hub.run(held)


if __name__ == "__main__":
    import uvloop
    sys.exit(uvloop.run(_main()))
