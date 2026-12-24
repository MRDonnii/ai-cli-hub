"""Stopper et af agenternes programmer og alt det, det selv har startet."""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import time
from pathlib import Path

GRACE_S = 3  # så længe må de selv lukke pænt ned
_ending: dict[int, asyncio.Task[None]] = {}


def _shared(pid: int) -> bool:
    """Forbindelsen til en maskine bruges også af andre samtaler, så den skal blive, selv om det var denne, der åbnede den."""
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().startswith(b"ssh: /tmp/aihub-ssh-")
    except OSError:
        return False


def family(pid: int, known: dict[int, str] | None = None) -> dict[int, str]:
    """Programmet, dets gruppe og alt, der er startet af dem: nummer og starttid, for et nummer kan blive brugt igen.
    known: dem, der blev fundet sidst. De skal med, også når den, der startede dem, er væk."""
    rows: dict[int, tuple[int, int, str]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            f = stat.read_text(errors="replace").rsplit(")", 1)[1].split()
            if f[0] != "Z":
                rows[int(stat.parent.name)] = (int(f[1]), int(f[2]), f[19])
        except (OSError, IndexError, ValueError):
            continue
    todo = [p for p, (_parent, group, born) in rows.items() if p == pid or group == pid or (known or {}).get(p) == born]
    children: dict[int, list[int]] = {}
    for p, (parent, _group, _born) in rows.items():
        children.setdefault(parent, []).append(p)
    found: dict[int, str] = {}
    while todo:
        p = todo.pop()
        if p not in found and not _shared(p):
            found[p] = rows[p][2]
            todo += children.get(p, [])
    return found


def send(pids: dict[int, str], sig: int) -> None:
    denied = []
    for pid in pids:
        try:
            os.kill(pid, sig)
        except PermissionError:  # startet med sudo
            denied.append(str(pid))
        except OSError:
            pass
    if denied:
        subprocess.run(["sudo", "-n", "kill", f"-{int(sig)}", *denied], stdin=subprocess.DEVNULL, capture_output=True)


async def _end(proc: asyncio.subprocess.Process) -> None:
    left = await asyncio.to_thread(family, proc.pid)
    await asyncio.to_thread(send, left, signal.SIGTERM)
    until = time.monotonic() + GRACE_S
    while left and time.monotonic() < until:
        await asyncio.sleep(0.1)
        left = await asyncio.to_thread(family, proc.pid, left)
    if left:
        await asyncio.to_thread(send, left, signal.SIGKILL)
    try:
        await asyncio.wait_for(proc.wait(), 5)
    except asyncio.TimeoutError:
        pass


def stop(proc: asyncio.subprocess.Process) -> None:
    """Der ventes ikke på det. Programmet skal være startet med start_new_session=True."""
    if proc.pid not in _ending:
        task = _ending[proc.pid] = asyncio.create_task(_end(proc))
        task.add_done_callback(lambda _t: _ending.pop(proc.pid, None))


async def stopped(timeout: float) -> None:
    """Når hubben lukker: vent på dem, der er ved at stoppe."""
    if _ending:
        await asyncio.wait(list(_ending.values()), timeout=timeout)
