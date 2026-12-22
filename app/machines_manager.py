"""Maskiner og Docker-containere, som hubben og dens agenter kan arbejde på via SSH.

Maskinerne står i DATA_DIR/machines.json:
[{"id": "server", "name": "Server", "ssh": "root@192.0.2.10", "docker": true, "note": "", "appdata": "/mnt/appdata"}]
Adgangen er SSH-nøglen i hubbens hjemmemappe. Der gemmes ingen adgangskoder.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
MACHINES_FILE = DATA_DIR / "machines.json"
SELF_CONTAINER = os.environ.get("AI_HUB_CONTAINER_NAME", "AI-CLI-Hub")
ACTIONS = ("start", "stop", "restart")
SKILL_ID = "servere"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SSH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9.:-]*$")
_SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=yes"]


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(MACHINES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [m for m in items if isinstance(m, dict) and m.get("id") and _SSH_RE.match(str(m.get("ssh", "")))]


def _get(mid: str) -> dict[str, Any]:
    for m in _load():
        if m["id"] == mid:
            return m
    raise KeyError(mid)


def _ssh(machine: dict[str, Any], command: str, timeout: int = 20) -> str:
    try:
        proc = subprocess.run(
            ["ssh", "-n", *_SSH_OPTS, machine["ssh"], command],
            capture_output=True, text=True, errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{machine['name']} svarede ikke inden for {timeout} sekunder")
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-400:] or f"Kommandoen fejlede på {machine['name']}")
    return proc.stdout


def _container_name(name: str) -> str:
    if not _NAME_RE.match(name or ""):
        raise ValueError("Ugyldigt containernavn")
    return name


def _probe(machine: dict[str, Any]) -> dict[str, Any]:
    info = {"id": machine["id"], "name": machine["name"], "ssh": machine["ssh"],
            "docker": bool(machine.get("docker")), "note": machine.get("note", ""),
            "online": False, "error": "", "load": "", "uptime_hours": None, "mem": ""}
    try:
        out = _ssh(machine, "cut -d' ' -f1-3 /proc/loadavg; cut -d' ' -f1 /proc/uptime; "
                            "awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}END{printf \"%.1f / %.1f GB\\n\",(t-a)/1048576,t/1048576}' /proc/meminfo", 10)
        lines = out.strip().splitlines()
        info.update(online=True, load=lines[0], uptime_hours=round(float(lines[1]) / 3600), mem=lines[2])
    except (RuntimeError, IndexError, ValueError) as exc:
        info["error"] = str(exc)
    return info


def list_machines() -> list[dict[str, Any]]:
    machines = _load()
    if not machines:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(machines))) as pool:
        return list(pool.map(_probe, machines))


def list_containers(mid: str) -> list[dict[str, Any]]:
    machine = _get(mid)
    if not machine.get("docker"):
        return []
    items = []
    for line in _ssh(machine, "docker ps -a --format '{{json .}}'").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        items.append({"name": row.get("Names", ""), "image": row.get("Image", ""), "state": row.get("State", ""),
                      "status": row.get("Status", ""), "self": row.get("Names") == SELF_CONTAINER})
    return sorted(items, key=lambda c: (c["state"] != "running", c["name"].lower()))


def container_logs(mid: str, name: str, tail: int = 200) -> str:
    tail = max(10, min(2000, int(tail)))
    return _ssh(_get(mid), f"docker logs --tail {tail} {shlex.quote(_container_name(name))} 2>&1")[-200_000:]


def container_action(mid: str, name: str, action: str) -> None:
    if action not in ACTIONS:
        raise ValueError("Ukendt handling")
    if _container_name(name) == SELF_CONTAINER:
        raise ValueError("Hubben kan ikke stoppe sig selv herfra. Brug Opdateringer.")
    _ssh(_get(mid), f"docker {action} {shlex.quote(name)}", timeout=90)


def terminal_command(mid: str, container: str | None = None) -> tuple[str, str]:
    machine = _get(mid)
    base = ["ssh", "-t", *_SSH_OPTS, machine["ssh"]]
    if not container:
        return machine["name"], shlex.join(base)
    name = shlex.quote(_container_name(container))
    remote = f"docker exec -it {name} sh -c 'command -v bash >/dev/null && exec bash || exec sh'"
    return f"{container} · {machine['name']}", shlex.join([*base, remote])


def sync_agent_skill() -> None:
    """Fortæller alle agenter hvilke maskiner de kan nå, som en fælles skill."""
    from app import skills_manager

    machines = _load()
    if not machines:
        return
    lines = []
    for m in machines:
        extra = " Docker: ja." if m.get("docker") else ""
        data = f" Containernes data: `{m['appdata']}`." if m.get("appdata") else ""
        note = f" {m['note']}" if m.get("note") else ""
        lines.append(f"- **{m['name']}**: `ssh {m['ssh']}`.{extra}{data}{note}")
    prompt = (
        "Du kan arbejde på disse maskiner med SSH fra hubben:\n\n" + "\n".join(lines) + "\n\n"
        "Regler:\n"
        "- Se på status og logs først (`docker ps`, `docker logs --tail 200 <navn>`, `docker inspect <navn>`).\n"
        "- Spørg brugeren, før du sletter noget, stopper en tjeneste eller genstarter en hel maskine.\n"
        "- Tag en kopi af en konfigurationsfil, før du ændrer den.\n"
        f"- Genstart aldrig containeren `{SELF_CONTAINER}` uden aftale. Den kører alle agenterne, også dig.\n"
        "- Skriv aldrig adgangskoder eller nøgler fra maskinerne i svar eller filer."
    )
    description = "Brug når opgaven handler om en server, en maskine eller en Docker-container. Viser hvilke der findes, og hvordan du når dem."
    current = next((s for s in skills_manager.list_skills() if s["id"] == SKILL_ID), None)
    if current and current.get("prompt") == prompt and current.get("description") == description:
        return
    skills_manager.upsert_skill(
        name="Servere og Docker", prompt=prompt, description=description, slug=SKILL_ID,
        skill_id=SKILL_ID if current else None, enabled=current.get("enabled", True) if current else True,
    )
