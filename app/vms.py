"""Testmaskiner: Windows og Linux i virtuelle maskiner på en Docker-server, som agenterne kan styre.

På den server, hubben selv kører på, kører de inde i hubbens egen container (app/vm_inside.py), når den har adgang til /dev/kvm.
Ellers går alt gennem `docker` på maskinerne fra machines_manager, med en container til hver. Der åbnes ingen porte på serveren:
skærm, kommandoer og filer føres gennem `docker exec`. Oplysningerne om en maskine ligger som labels på containeren. Det, hubben selv har brug for at
huske (om den er færdig installeret, og hvad der er i gang), ligger i DATA_DIR/vm-state.json.
"""
from __future__ import annotations

import base64
import fcntl
import io
import json
import os
import re
import secrets
import shlex
import signal
import struct
import subprocess
import sys
import tarfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

from app import handover, vm_inside
from app import machines_manager as mm

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
KEY_FILE = DATA_DIR / "vm-key"
KNOWN_HOSTS = DATA_DIR / "vm-known-hosts"
STATE_FILE = DATA_DIR / "vm-state.json"
SETTINGS_FILE = DATA_DIR / "vm-settings.json"  # den fælles tid for alle testmaskiner
PREFIX = "aihub-vm-"
LABEL = "dk.aihub.vm"
WIN_IMAGE = "dockurr/windows"
LINUX_IMAGE = "qemux/qemu"
USBIP_IMAGE = "aihub-usbip"
QMP_SOCK = "/run/aihub-qmp.sock"
IDLE_MINUTES = 30  # så længe må en testmaskine stå ubrugt, før den slukker selv, til der er valgt en anden fælles tid
FORGOTTEN = 4 * 3600  # en skærm eller terminal, der ikke er rørt så længe, tæller som glemt
WAKE = 300
AGENT_IDLE = 600  # har kun agenter brugt den, siden den blev tændt, slukker den så hurtigt efter dem
RECENT = 600  # så længe efter en kommando regnes den, der gav den, stadig for at være i gang
_MARK = "aihub-brug"  # står på forbindelser, der selv holder maskinen tændt. Dem fra før, maskinerne selv slukkede, har det ikke.

SYSTEMS: dict[str, dict[str, Any]] = {
    "win11": {"name": "Windows 11", "family": "windows", "version": "11", "ram": 8, "disk": 80, "cpu": 4},
    "win10": {"name": "Windows 10", "family": "windows", "version": "10", "ram": 6, "disk": 64, "cpu": 4},
    "win2025": {"name": "Windows Server 2025", "family": "windows", "version": "2025", "ram": 6, "disk": 64, "cpu": 4},
    "ubuntu": {"name": "Ubuntu 24.04", "family": "linux", "ram": 4, "disk": 40, "cpu": 2,
               "url": "https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img", "desktop": "ubuntu-desktop-minimal"},
    "debian": {"name": "Debian 13", "family": "linux", "ram": 4, "disk": 40, "cpu": 2,
               "url": "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-generic-amd64.qcow2", "desktop": "task-gnome-desktop"},
}
LANGUAGES = {"da": ("Danish", "da_DK.UTF-8", "dk"), "en": ("English", "en_US.UTF-8", "us"), "de": ("German", "de_DE.UTF-8", "de"),
             "sv": ("Swedish", "sv_SE.UTF-8", "se"), "nb": ("Norwegian", "nb_NO.UTF-8", "no")}

_NAME_RE = re.compile(r"aihub-vm-[a-z0-9][a-z0-9-]{0,40}\Z")
_PATH_RE = re.compile(r"/[^\0\n\r:]{1,240}\Z")
_jobs: dict[tuple[str, str], dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_probes: dict[tuple[str, str], tuple[str, float, Future]] = {}
_probe_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="vm-klar")


# --- Kørsel på serveren ---

@contextmanager
def alone(mid: str, name: str):
    """Kun én handling ad gangen på en testmaskine, også når siden, en agent og containerlisten vil noget samtidig."""
    folder = DATA_DIR / "vm-locks"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"{mid}.{name}", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Testmaskinen er i gang med noget andet. Prøv igen om lidt.")
        yield


def _host(mid: str) -> dict[str, Any]:
    machine = mm._get(mid)
    if not machine.get("docker"):
        raise ValueError(f"{machine['name']} har ikke Docker")
    return machine


def _run(mid: str, command: str, data: bytes | None = None, timeout: int = 60, host: bool = False) -> bytes:
    """Kører en Docker-kommando, eller med `host` en kommando på selve serveren."""
    return mm.run(_host(mid), command, data=data or b"", timeout=timeout, docker=not host, mux=True)


def _name(name: str) -> str:
    if not _NAME_RE.match(name or ""):
        raise ValueError("Ukendt testmaskine")
    return name


def _path(path: str) -> str:
    path = (path or "").rstrip("/")
    if not _PATH_RE.match(path) or ".." in path.split("/"):
        raise ValueError("Ugyldig sti")
    return path


# --- Overblik ---

def host_info(mid: str) -> dict[str, Any]:
    """Hvad serveren kan: KVM, ledig RAM, kerner og drev med plads."""
    mine = vm_inside.here(mid)
    if mine and vm_inside.usable():
        return vm_inside.host_info()
    out = _run(mid, "test -e /dev/kvm && echo kvm=1 || echo kvm=0; echo cpu=$(nproc); "
                    "awk '/MemTotal/{print \"total=\"$2}/MemAvailable/{print \"free=\"$2}' /proc/meminfo; "
                    "df -kPT 2>/dev/null | sed -n '2,$s/^/df=/p'", host=True).decode("utf-8", "replace")
    info: dict[str, Any] = {"kvm": False, "cpu": 0, "ram_total": 0, "ram_free": 0, "disks": [], "spare": 2, "inside": False, "could_be_inside": mine}
    seen: set[str] = set()
    for line in out.splitlines():
        key, _, val = line.partition("=")
        if key == "kvm":
            info["kvm"] = val == "1"
        elif key == "cpu":
            info["cpu"] = int(val or 0)
        elif key == "total":
            info["ram_total"] = round(int(val) / 1048576, 1)
        elif key == "free":
            info["ram_free"] = round(int(val) / 1048576, 1)
        elif key == "df":
            row = re.search(r"\s(\S+)\s+(\d+)\s+\d+\s+(\d+)\s+\S+\s+(/.*)$", val)
            if not row:
                continue
            fs, size, free, mount = row[1], int(row[2]) * 1024, int(row[3]) * 1024, row[4]
            if fs in ("tmpfs", "devtmpfs", "overlay", "squashfs", "rootfs", "vfat", "efivarfs", "iso9660") or size < 30e9 or mount in seen:
                continue
            if re.match(r"^/(boot|proc|sys|dev|run|var/lib/docker|etc)(/|$)", mount):
                continue
            seen.add(mount)
            info["disks"].append({"path": mount, "fs": fs, "free_gb": int(free / 1e9), "size_gb": int(size / 1e9)})
    # Hurtige lokale drev først, samlede netværksvisninger som Unraids /mnt/user til sidst. Et drev til midlertidige ting er et dårligt sted at blive boende.
    info["disks"].sort(key=lambda d: (d["fs"].startswith("fuse") or d["fs"] in ("nfs", "nfs4", "cifs"), bool(re.search(r"te?mp|cache|scratch", d["path"].lower())), "nvme" not in d["path"], -d["free_gb"]))
    for d in info["disks"]:
        base = "/domains" if d["path"].startswith("/mnt/") and "/user" not in d["path"] else ""
        d["suggest"] = f"{d['path'].rstrip('/')}{base}/AI-Testmaskiner"
    return info


def _guest_ready(mid: str, vm: dict[str, Any]) -> bool:
    """Om agenterne kan køre kommandoer på den, og Linux er færdig med at sætte sig selv op."""
    check = "echo ok" if vm["family"] == "windows" else "cloud-init status 2>/dev/null | grep -qE 'running|not (run|started)' || echo ok"
    try:
        ok = guest_exec(mid, vm["name"], check, timeout=20, vm=vm)["output"].strip().endswith("ok")
    except (RuntimeError, ValueError, OSError):
        return False
    if ok:
        if vm.get("inside"):
            vm_inside.mark_installed(vm["name"])
        _remember(mid, vm["name"], installed=True, ready=vm.get("started_at", ""))
    return ok


def _guest_ready_soon(mid: str, vm: dict[str, Any], wait: float) -> bool:
    """Som _guest_ready, men venter kun kort. En maskine, der er ved at starte, må ikke holde siden tilbage."""
    key = (mid, vm["name"])
    started, asked, future = _probes.get(key, ("", 0.0, None))
    old = future.result() if future and future.done() and started == vm["started_at"] else None
    if future is None or started != vm["started_at"] or (future.done() and time.monotonic() - asked > (30 if old else 8)):
        future = _probe_pool.submit(_guest_ready, mid, vm)
        _probes[key] = (vm["started_at"], time.monotonic(), future)
    if old is not None:
        return old
    try:
        return future.result(timeout=wait)
    except FutureTimeout:
        return False


def list_vms(mid: str, probe: bool = True, wait: float = 3) -> list[dict[str, Any]]:
    names = vm_inside.names()
    vms = [{**vm_inside.state(n), "host": mid} for n in names] if names and vm_inside.here(mid) else []
    try:
        vms += [v for v in _docker_vms(mid) if v["name"] not in names]
    except RuntimeError:
        if not vms:  # dem herinde kan bruges, selvom Docker ikke svarer
            raise
    if probe:
        up = [v for v in vms if v["state"] == "running"]
        if up:
            with ThreadPoolExecutor(max_workers=min(8, len(up))) as pool:
                for vm, ok in zip(up, pool.map(lambda v: _guest_ready_soon(mid, v, wait), up)):
                    vm["ready"] = ok
    return sorted(vms, key=lambda v: str(v.get("title", v["name"])).lower())


def _docker_vms(mid: str) -> list[dict[str, Any]]:
    out = _run(mid, f"docker ps -aq --filter label={LABEL} | xargs -r docker inspect --format '{{{{json .Name}}}}|{{{{.HostConfig.RestartPolicy.Name}}}}|{{{{json .State}}}}|{{{{json .Config.Labels}}}}'").decode()
    vms: list[dict[str, Any]] = []
    for line in out.splitlines():
        name, restart, rest = line.split("|", 2)
        decoder = json.JSONDecoder()
        state, end = decoder.raw_decode(rest)
        meta = json.loads(json.loads(rest[end + 1:]).get(LABEL) or "{}")
        # 130, 137 og 143: den blev slukket udefra. Det er kun en fejl, hvis serveren løb tør for hukommelse.
        stopped = state.get("ExitCode") in (130, 137, 143) and not state.get("OOMKilled")
        vms.append({**meta, "name": json.loads(name).lstrip("/"), "host": mid, "state": state["Status"], "ready": False, "restart": restart,
                    "error": state.get("Error", ""), "exit_code": 0 if stopped else state.get("ExitCode", 0), "started_at": state.get("StartedAt", "")})
    return vms


# Billedernes egne beskeder på engelsk -> hvad der sker lige nu.
_STEPS = (
    (r"fail|error|not found", "Prøver igen"), (r"^(requesting|retrying)", "Finder {system} hos Microsoft"),
    (r"^download completed", "Pakker {system} ud"), (r"^downloading", "Henter {system}"), (r"^verifying", "Kontrollerer det hentede"),
    (r"^extracting", "Pakker {system} ud"), (r"^(building|adding|writing|creating overlay|detect)", "Gør installationen klar"),
    (r"^(creating|resizing|converting|initializing disk)", "Gør disken klar"), (r"^(starting|initializing)", "Gør klar"),
)


# De fejl fra billederne, som brugeren selv kan gøre noget ved. Resten vises, som de er.
_PROBLEMS = (
    (r"blocked|download", "Windows kunne ikke hentes fra Microsoft. Prøv igen om lidt, eller lav en ny med din egen Windows-fil."),
    (r"requires at least (\S+) ?G\w* of RAM", "Den skal have mindst {0} GB hukommelse. Slet den, og lav en ny med mere."),
    (r"insufficient free disk space|enough space|disk full", "Der er ikke plads nok på serverens disk."),
)


def _problem(text: str) -> str:
    text = re.sub(r"^.*?ERROR:?\s*", "", text)[:300]
    for pattern, danish in _PROBLEMS[::-1]:  # pladsmangel først, for den nævner også ordet download
        found = re.search(pattern, text, re.I)
        if found:
            return danish.format(*found.groups())
    return text


def _read_step(html: str, vm: dict[str, Any], installed: bool) -> tuple[str, float | None]:
    text = re.sub(r"<[^>]*>", "", html).strip()
    percent = re.search(r"(\d{1,3}(?:\.\d+)?)%", text)
    for pattern, step in _STEPS if not installed else ():
        if text and re.search(pattern, text, re.I):
            return step.format(system=vm.get("system_name", "systemet")), float(percent.group(1)) if percent else None
    slow = " (ca. 15-20 minutter)" if vm.get("inside") and vm.get("family") == "windows" else ""
    return ("Starter" if installed else f"Installerer {vm.get('system_name', '')}".strip() + slow), None


def _look_inside(mid: str, names: list[str]) -> dict[str, dict[str, str]]:
    """Fremskridt, gemt ren tilstand og sidste fejl for flere containere i ét kald."""
    script = (f"for n in {' '.join(map(_name, names))}; do echo \"@@ $n\"; "
              "docker exec $n sh -c 'echo \"html $(tr -d \"\\n\" < /run/shm/msg.html 2>/dev/null)\"; test -d /storage/.ren && echo saved 1 || echo saved 0' 2>/dev/null; "
              "echo \"log $(docker logs --tail 40 $n 2>&1 | grep -aE 'ERROR' | tail -1)\"; done")
    found: dict[str, dict[str, str]] = {}
    current: dict[str, str] = {}
    for line in _run(mid, script, timeout=30).decode("utf-8", "replace").splitlines():
        key, _, val = line.partition(" ")
        if key == "@@":
            current = found[val] = {}
        elif key in ("html", "saved", "log"):
            current[key] = re.sub(r"\x1b\[[0-9;]*m", "", val).strip()
    return found


def overview(mid: str) -> list[dict[str, Any]]:
    """Listen til siden: uden koder, og med hvad hver maskine er i gang med."""
    vms = list_vms(mid)
    known = _state(mid)
    mine = vm_inside.here(mid)
    ask = [v["name"] for v in vms if not v.get("inside") and ((v["state"] == "running" and (not v["ready"] or "saved" not in known.get(v["name"], {})))
           or (v["exit_code"] and not known.get(v["name"], {}).get("installed")))]
    inside = _look_inside(mid, ask) if ask else {}
    with _jobs_lock:
        jobs = {name: dict(job) for (host, name), job in _jobs.items() if host == mid}
    out = []
    for vm in vms:
        name, job, note, see = vm["name"], jobs.pop(vm["name"], None), known.get(vm["name"], {}), inside.get(vm["name"], {})
        installed = bool(vm["ready"] or _installed(mid, name))
        saved = (vm_inside.folder(name) / ".ren").is_dir() if vm.get("inside") else bool(note.get("saved"))
        if "saved" in see:
            saved = see["saved"] == "1"
            if saved != note.get("saved"):
                _remember(mid, name, saved=saved)
        step, progress, error, busy = "", None, vm["error"], ""
        if vm["state"] == "running" and not vm["ready"]:
            step, progress = _read_step(see.get("html", ""), vm, installed)
        elif vm["state"] != "running" and not installed:
            step = "Ikke installeret færdig"
            if vm["exit_code"] and not error:
                error = _problem(see.get("log", ""))
        if job:
            error = job["error"] or error
            if not job["done"]:
                step, progress = job["step"], None
                if job["action"] == "create":
                    vm["state"] = "creating"
                else:
                    busy = job["action"]
        # Kun dem i egen container på denne server har en grund. Tom betyder, at de kan flytte ind.
        stay = vm_inside.why_not_move(vm, installed) if mine and not vm.get("inside") else None
        out.append({**{k: vm.get(k) for k in _PUBLIC}, "stay": stay, "ready": vm["ready"] and not busy, "step": step, "progress": progress, "error": error, "saved": saved, "busy": busy,
                    "idle": _idle(note), "own_idle": "idle" in note, "auto_off": vm["state"] == "exited" and note.get("auto_off") == vm["started_at"]})
    for name, job in jobs.items():
        if job["action"] in ("create", "delete"):  # containeren findes ikke endnu, eller den er lige fjernet
            busy = "" if job["done"] or job["action"] == "create" else "delete"
            out.append({**{k: job["vm"].get(k) for k in _PUBLIC}, "name": name, "state": "creating", "ready": False, "step": "" if job["done"] else job["step"],
                        "progress": None, "error": job["error"], "saved": False, "busy": busy, "idle": _idle(known.get(name, {})), "own_idle": "idle" in known.get(name, {}), "auto_off": False})
    return sorted(out, key=lambda v: str(v["title"] or v["name"]).lower())


_PUBLIC = ("name", "title", "system", "system_name", "family", "state", "ram", "disk", "cpu", "created_at", "desktop", "inside")


# --- Hukommelse og opgaver i baggrunden ---

def _state(mid: str) -> dict[str, dict[str, Any]]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8")).get(mid, {})
    except (OSError, ValueError, AttributeError):
        return {}


def _remember(mid: str, name: str, **facts: Any) -> None:
    """Gemmer kun ændringer. En værdi på None fjernes."""
    old = _state(mid).get(name, {})
    if all(old.get(k) == v for k, v in facts.items()):
        return
    with mm.edit_json(STATE_FILE, {}) as data:
        note = data.setdefault(mid, {}).setdefault(name, {})
        note.update(facts)
        for key in [k for k, v in note.items() if v is None]:
            del note[key]


def _forget(mid: str, name: str) -> None:
    _probes.pop((mid, name), None)
    _use_file(mid, name).unlink(missing_ok=True)
    (DATA_DIR / "vm-locks" / f"{mid}.{_name(name)}").unlink(missing_ok=True)
    with mm.edit_json(STATE_FILE, {}) as data:
        data.get(mid, {}).pop(name, None)


def forget_machine(mid: str) -> None:
    """Maskinen er fjernet fra listen. Dens testmaskiner findes stadig på den og dukker op igen, hvis den tilføjes."""
    with mm.edit_json(STATE_FILE, {}) as data:
        data.pop(mid, None)
    with _jobs_lock:
        for key in [k for k in _jobs if k[0] == mid]:
            del _jobs[key]


def working() -> bool:
    with _jobs_lock:
        return any(not job["done"] for job in _jobs.values())


def check_idle(mid: str) -> None:
    with _jobs_lock:
        if any(host == mid and not job["done"] for (host, _), job in _jobs.items()):
            raise ValueError("En testmaskine på den er ved at blive lavet eller ændret. Vent, til den er færdig.")
    # Uden serveren på listen kan ingen se dem eller slukke dem, og de ville blive ved med at køre.
    if (up := vm_inside.on()) and vm_inside.here(mid):
        titles = ", ".join(str(vm_inside.meta(name).get("title") or name) for name in up)
        raise ValueError(f"Hubben kører selv testmaskiner for den: {titles}. Sluk dem først under Testmaskiner.")


_DOING = {"create": "Gør klar", "start": "Starter", "stop": "Slukker", "restart": "Genstarter", "save": "Gemmer som ren", "reset": "Går tilbage til ren", "delete": "Sletter", "move": "Flytter ind i hubben"}


def _start_job(mid: str, vm: dict[str, Any], action: str, wait_for_host: bool = False) -> threading.Thread:
    """Kører en handling i baggrunden. Den står i filen, til den er færdig, så en genstart af hubben ikke taber den."""
    key = (mid, vm["name"])
    vm = {k: v for k, v in vm.items() if k not in ("state", "ready", "error", "exit_code", "started_at", "host", "restart")}
    with _jobs_lock:
        if key in _jobs and not _jobs[key]["done"]:
            raise ValueError(f"Vent lidt, den er ved at blive klar ({_DOING[_jobs[key]['action']].lower()})")
        job = _jobs[key] = {"action": action, "vm": vm, "step": _DOING[action], "done": False, "error": ""}
    try:
        _remember(mid, vm["name"], job={"action": action, "vm": vm, "error": ""})
    except BaseException:  # ellers stod den som i gang, til hubben blev genstartet
        with _jobs_lock:
            _jobs.pop(key, None)
        raise

    def work() -> None:
        try:
            for left in range(20 if wait_for_host else 0, 0, -1):
                try:
                    if not vm.get("inside"):
                        _run(mid, "docker version >/dev/null", timeout=20)
                    break
                except RuntimeError:
                    if left == 1:
                        raise
                    time.sleep(15)
            if action == "create":
                with alone(mid, vm["name"]):
                    _create(mid, vm, job)
            else:
                _action(mid, vm, action)
        except Exception as exc:
            error = "Maskinen er ikke længere på listen" if isinstance(exc, KeyError) else str(exc) or "Det gik ikke"
            try:
                _remember(mid, vm["name"], job={"action": action, "vm": vm, "error": error})
            finally:
                job.update(error=error, done=True)  # først nu kan en ny opgave starte og skrive sin egen linje i filen
            return
        try:
            if action != "delete":
                _remember(mid, vm["name"], job=None)
        finally:
            with _jobs_lock:
                _jobs.pop(key, None)

    thread = threading.Thread(target=work, daemon=True, name=f"vm-{action}")
    thread.start()
    return thread


def resume_jobs() -> None:
    """Efter en genstart af hubben: gør det færdigt, der blev afbrudt."""
    machines = {m["id"] for m in mm._load()}
    for mid in machines:
        for name, note in _state(mid).items():
            job = note.get("job")
            if not job or not _NAME_RE.match(name):
                continue
            action, vm = job["action"], job["vm"]
            if job["error"] or action in ("start", "stop", "restart"):
                if action in ("create", "delete") and job["error"]:
                    _jobs[(mid, name)] = {"action": action, "vm": vm, "step": "", "done": True, "error": job["error"]}
                else:
                    _remember(mid, name, job=None)
                continue
            _start_job(mid, vm, action, wait_for_host=True)


def start_action(mid: str, name: str, action: str) -> None:
    """Handling fra siden. Kører i baggrunden, og `overview` viser, hvordan det går."""
    if action not in _DOING or action == "create":
        raise ValueError("Ukendt handling")
    job = _jobs.get((mid, _name(name)))
    vm = next((v for v in list_vms(mid, probe=False) if v["name"] == name), None)
    if vm and job and job["action"] == "create" and job["error"] and action == "start":
        with alone(mid, name):
            pass
        _start_job(mid, job["vm"], "create")
        return
    if not vm:
        if not job or not job["done"]:
            raise ValueError("Testmaskinen findes ikke" if not job else "Vent, til den er oprettet")
        if action not in ("start", "delete"):
            raise ValueError("Testmaskinen blev ikke oprettet. Prøv igen, eller slet den.")
        with alone(mid, name):
            pass
        _start_job(mid, job["vm"], "create" if action == "start" else "delete")
        return
    if action in ("save", "reset"):
        note = _state(mid).get(name, {})
        if not _installed(mid, name) and not (vm["state"] == "running" and _guest_ready(mid, vm)):
            raise ValueError("Vent, til maskinen er installeret færdig")
        if action == "reset" and not vm.get("inside") and note.get("saved") is False:
            raise ValueError("Gem først en ren tilstand")
    if action == "move" and (vm.get("inside") or not vm_inside.here(mid)):
        raise ValueError("Testmaskinen kører allerede inde i hubben" if vm.get("inside") else "Kun testmaskiner på hubbens egen server kan flytte ind i den")
    with alone(mid, name):
        pass
    _start_job(mid, {**vm, "on": vm["state"] == "running"}, action)


def _vm(mid: str, name: str) -> dict[str, Any]:
    for vm in list_vms(mid, probe=False):
        if vm["name"] == _name(name):
            return vm
    raise ValueError("Testmaskinen findes ikke")


# --- Tænder, når den skal bruges, og slukker selv igen ---

def _use_file(mid: str, name: str) -> Path:
    folder = DATA_DIR / "vm-use"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{mid}.{_name(name)}"


class Use:
    """Så længe den er åben, slukker testmaskinen ikke selv.

    Det er en lås på en fil, for agenternes kommandoer kører uden for hubben. Går en af dem ned, slipper låsen af sig selv.
    Filens tid er sidst, maskinen blev brugt, så den huskes også, når hubben genstarter.
    """

    def __init__(self, mid: str, name: str, forgotten: bool = False):
        """`forgotten`: den åbnes igen, men ingen har rørt den længe, så den tæller først med, når den bliver rørt."""
        self._file = open(_use_file(mid, name), "a")
        self._held = not forgotten
        if self._held:
            fcntl.flock(self._file, fcntl.LOCK_SH)  # er den ved at slukke, ventes der, til den er slukket
            self._sign()

    def _sign(self) -> None:
        """Skriver, hvem der brugte den og hvornår. Det sætter også filens tid."""
        os.write(self._file.fileno(), f"{int(time.time())} {_caller()}\n".encode())

    def touch(self) -> None:
        if not self._held:
            try:
                fcntl.flock(self._file, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            self._held = True
        os.utime(self._file.fileno())

    def rest(self) -> None:
        """Den er åben, men ingen har rørt den længe."""
        if self._held:
            fcntl.flock(self._file, fcntl.LOCK_UN)
            self._held = False

    def __enter__(self) -> "Use":
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self._held:
            self._sign()
        self._file.close()


def _caller() -> str:
    """Samtalen, kommandoen kommer fra. "-", når det ikke vides, f.eks. når det er brugeren selv."""
    return os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CODEX_THREAD_ID") or "-"


def _used_by_others(mid: str, name: str) -> bool:
    """Om en anden har brugt den for nylig. En, der ikke vides hvem er, regnes for en anden."""
    me, now = _caller(), time.time()
    for line in _use_file(mid, name).read_text().splitlines():
        when, _, who = line.partition(" ")
        if now - int(when) < RECENT and (who != me or me == "-"):
            return True
    return False


def _only_agents(mid: str, name: str) -> bool:
    """Om det kun er agenter, der har brugt den, siden den blev tændt. Så er der ingen, der sidder og kigger på den."""
    who = [line.partition(" ")[2] for line in _use_file(mid, name).read_text().splitlines()]
    return bool(who) and "-" not in who


def _old_connection(name: str) -> bool:
    """Om en terminal, en kommando eller en skærm fra før, maskinerne selv slukkede, stadig er i gang. De har ingen lås, så de findes på deres proces."""
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            line = (proc / "cmdline").read_bytes().decode("utf-8", "replace")
            if _MARK in line or not (f"HostKeyAlias={name}\0" in line or (f"docker exec -i {name} " in line and "127.0.0.1 5900" in line)):
                continue
            if not os.readlink(proc / "fd/0").startswith("/dev/pts/"):
                return True
            tty = os.stat(proc / "fd/0")
            if time.time() - max(tty.st_atime, tty.st_mtime) < FORGOTTEN:
                return True
        except PermissionError:  # serverens egen docker kører som root
            return True
        except OSError:  # den er lige blevet færdig
            continue
    return False


def stop_if_free(mid: str, name: str, force: bool = False) -> str:
    """Agentens `stop`. Slukker kun, hvis ingen andre er i gang med den. Ellers fås grunden."""
    idle = _idle(_state(mid).get(name, {}))
    later = f"så den er stadig tændt. {f'Den slukker selv, når den ikke har været brugt i {idle_text(idle)}.' if idle else 'Den er sat til aldrig at slukke selv.'}"
    with open(_use_file(mid, name), "a") as used:
        try:
            fcntl.flock(used, fcntl.LOCK_EX | fcntl.LOCK_NB)  # holdes, til den er slukket, så ingen begynder midt i det
        except BlockingIOError:
            return f"Den bliver brugt af en anden lige nu, {later}"
        if _vm(mid, name)["state"] == "exited":
            return ""
        if _old_connection(name):
            return f"Den bliver brugt af en anden lige nu, {later}"
        if not force and _used_by_others(mid, name):
            return f"En anden har brugt den inden for de sidste {RECENT // 60} minutter, {later} Vil brugeren have den slukket nu, så skriv: testmaskine stop {name} --force"
        vm_action(mid, name, "stop")
        used.truncate(0)
    return ""


@contextmanager
def changing(mid: str, name: str, action: str):
    """Alt andet end sluk og slet tæller som brug, så den ikke slukker selv midt i det eller lige bagefter."""
    with nullcontext() if action in ("stop", "delete") else Use(mid, name), alone(mid, name):
        yield


def _why_off(mid: str, vm: dict[str, Any]) -> str:
    """Hvorfor en maskine, der lige er tændt, er slukket igen."""
    if vm["error"]:
        return vm["error"]
    if not vm["exit_code"]:
        return "Testmaskinen blev slukket, mens den startede"
    return _problem(_look_inside(mid, [vm["name"]]).get(vm["name"], {}).get("log", "")) or "Testmaskinen gik i stå, da den blev tændt"


def wake(mid: str, name: str, guest: bool = True) -> None:
    """Tænder maskinen, hvis den er slukket, og venter, til den er klar. `guest`: der skal køres noget inde i den."""
    limit = time.monotonic() + WAKE
    vm, started = _vm(mid, name), False
    while vm["state"] != "running":
        try:
            with alone(mid, name):
                print("Tænder testmaskinen …", file=sys.stderr, flush=True)
                _turn_on(mid, vm)
                started = True
        except ValueError:  # en anden er i gang med den
            if time.monotonic() > limit:
                raise
            time.sleep(3)
        vm = _vm(mid, name)
        if started and vm["state"] != "running":
            raise RuntimeError(_why_off(mid, vm))
    if not (started or guest) or _state(mid).get(name, {}).get("ready") == vm["started_at"]:
        return
    while not _guest_ready(mid, vm):
        time.sleep(3)
        vm = _vm(mid, name)
        if vm["state"] != "running":
            raise RuntimeError(_why_off(mid, vm))
        if not _installed(mid, name):
            return  # den er ved at blive installeret, og det tager for længe at vente på
        if time.monotonic() > limit:
            if guest:
                raise RuntimeError("Testmaskinen er tændt, men svarer ikke endnu. Prøv igen om lidt.")
            return


def _common() -> tuple[int, float]:
    """Den fælles tid i minutter, og hvornår den sidst blev ændret."""
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return int(data["idle"]), float(data.get("at", 0))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return IDLE_MINUTES, 0.0


def common_idle() -> int:
    return _common()[0]


def _idle(note: dict[str, Any]) -> int:
    """Maskinens egen tid, hvis den har en. Ellers den fælles."""
    return note["idle"] if "idle" in note else common_idle()


def idle_text(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    parts = [f"{hours} {'time' if hours == 1 else 'timer'}"] if hours else []
    if rest:
        parts.append(f"{rest} {'minut' if rest == 1 else 'minutter'}")
    return " og ".join(parts)


def _check_minutes(minutes: int) -> None:
    if minutes and not 5 <= minutes <= 1440:
        raise ValueError("Vælg mellem 5 minutter og 24 timer")


def set_common_idle(minutes: int) -> None:
    """Gælder alle testmaskiner uden deres egen tid, også nye. 0: de slukker aldrig selv."""
    _check_minutes(minutes)
    if minutes != common_idle():
        with mm.edit_json(SETTINGS_FILE, {}) as data:
            data.update(idle=minutes, at=time.time())  # for dem, der følger den, tæller tiden fra nu
    sync_agent_skill()  # også når tiden er den samme: gik det galt sidst, rettes teksten nu


def set_idle(mid: str, name: str, minutes: int | None) -> None:
    """Hvor længe den må stå ubrugt. 0: den slukker aldrig selv. None: som de andre."""
    if minutes is not None:
        _check_minutes(minutes)
    _vm(mid, name)
    _use_file(mid, name).touch()  # tiden tæller fra nu
    _remember(mid, name, idle=minutes)


def _usb_in_use(mid: str, name: str) -> bool:
    """Trækkes en enhed ud af serveren, bliver den stående i maskinen og venter. Den tæller kun, mens den sidder i."""
    if vm_inside.has(name):
        return False
    ports = usb_attached(mid, name)
    return bool(ports) and any(d["port"] in ports for d in usb_devices(mid))


# Hvornår hubben første gang så hver maskine tændt. Kun i hukommelsen: har hubben været lukket, får alle fuld tid igen.
_seen: dict[tuple[str, str], tuple[str, float]] = {}
_clock = 0.0


def turn_off_unused() -> None:
    """Hvert minut: sluk de testmaskiner, ingen har brugt længe."""
    global _clock
    clock = time.time() - time.monotonic()
    if abs(clock - _clock) > 60:  # uret er stillet, eller serveren har sovet, så filernes tider passer ikke
        _seen.clear()
    _clock = clock
    for machine in mm._load():
        if not machine.get("docker"):
            continue
        try:
            running = [vm for vm in list_vms(machine["id"], probe=False) if vm["state"] == "running" or vm["restart"] not in ("", "no")]
        except (KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            continue  # serveren kan ikke nås lige nu
        for vm in running:
            try:
                if vm["restart"] not in ("", "no"):  # den må ikke starte sammen med serveren
                    _run(machine["id"], f"docker update --restart no {_name(vm['name'])}")
                if vm["state"] == "running":
                    _turn_off_if_unused(machine["id"], vm)
            except Exception as exc:  # en fejl på én må ikke holde de andre tændt
                print(f"[AI-CLI-Hub] {vm['name']} kunne ikke slukkes: {exc}", flush=True)


def _turn_off_if_unused(mid: str, vm: dict[str, Any]) -> None:
    name, note = _name(vm["name"]), _state(mid).get(vm["name"], {})
    with open(_use_file(mid, name), "a") as used:
        def still_used() -> None:
            os.utime(used.fileno())

        started, since = _seen.get((mid, name), ("", 0.0))
        if started != vm["started_at"]:  # lige tændt. Hubbens eget ur bruges, for serverens kan gå forkert.
            _seen[(mid, name)] = (vm["started_at"], time.monotonic())
            return still_used()

        def left() -> tuple[int, float]:
            """Grænsen og hvor længe den har stået stille, i sekunder. Læses forfra hver gang: tiden kan være rettet."""
            own, (common, changed) = _state(mid).get(name, {}), _common()
            quiet = time.time() - os.fstat(used.fileno()).st_mtime
            if "idle" not in own and 0 <= time.time() - changed < quiet:
                quiet = time.time() - changed  # den fælles tid er lige ændret
            limit = own.get("idle", common) * 60
            return (min(limit, AGENT_IDLE) if _only_agents(mid, name) else limit), quiet

        if not left()[0]:
            return
        try:
            fcntl.flock(used, fcntl.LOCK_EX | fcntl.LOCK_NB)  # holdes, til den er slukket, så ingen begynder midt i det
        except BlockingIOError:
            return still_used()
        with _jobs_lock:
            job = _jobs.get((mid, name))
            if job and not job["done"]:
                return still_used()
        try:
            with alone(mid, name):
                pass
        except ValueError:  # en agent gemmer den f.eks. som ren
            return still_used()
        if not _installed(mid, name) and (_guest_ready(mid, vm) or time.monotonic() - since < FORGOTTEN):
            return still_used()  # den er ved at blive installeret. Tiden tæller først, når den er færdig.
        limit, quiet = left()
        if not limit or quiet < limit:
            return
        if _old_connection(name):
            return still_used()
        try:
            if _usb_in_use(mid, name):
                return still_used()
        except (RuntimeError, ValueError, LookupError):
            if quiet < limit + 1800:  # prøv igen lidt endnu, men den må ikke stå tændt for altid
                return
        if not handover.is_active() or handover.resting():
            return
        live = _vm(mid, name)  # listen kan være minutter gammel, hvis en anden maskine lige er slukket
        if (live["state"], live["started_at"]) != (vm["state"], vm["started_at"]):
            return still_used()
        limit, quiet = left()  # tjekkene tager tid, og imens kan tiden være rettet
        if not limit or quiet < limit:
            return
        _start_job(mid, vm, "stop").join()
        used.truncate(0)
        if not _state(mid).get(name, {}).get("job"):
            _remember(mid, name, auto_off=vm["started_at"])


# --- Opret ---

def public_key() -> str:
    pub = KEY_FILE.with_name(KEY_FILE.name + ".pub")
    if not KEY_FILE.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "ai-cli-hub-vm", "-f", str(KEY_FILE)], check=True)
    return pub.read_text(encoding="utf-8").strip()


def _tar(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, text in files.items():
            raw = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(raw), 0o644
            tar.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


_WIN_SETUP = r"""$ProgressPreference = 'SilentlyContinue'
$log = 'C:\OEM\setup.log'
function Say($t) { "$(Get-Date -Format s) $t" | Out-File $log -Append -Encoding utf8 }
powercfg /change standby-timeout-ac 0
powercfg /change monitor-timeout-ac 0
powercfg /hibernate off
for ($i = 0; $i -lt 3 -and -not (Get-Service sshd -ErrorAction SilentlyContinue); $i++) {
  try { Say 'OpenSSH fra Windows'; Add-WindowsCapability -Online -Name 'OpenSSH.Server~~~~0.0.1.0' | Out-Null } catch { Say $_; Start-Sleep 15 }
}
if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
  try {
    Say 'OpenSSH fra GitHub'
    Invoke-WebRequest 'https://github.com/PowerShell/Win32-OpenSSH/releases/latest/download/OpenSSH-Win64.zip' -OutFile C:\OEM\ssh.zip -UseBasicParsing
    Expand-Archive C:\OEM\ssh.zip 'C:\Program Files' -Force
    & 'C:\Program Files\OpenSSH-Win64\install-sshd.ps1' | Out-Null
  } catch { Say $_ }
}
New-Item -Force -ItemType Directory C:\ProgramData\ssh | Out-Null
$keys = 'C:\ProgramData\ssh\administrators_authorized_keys'
Copy-Item C:\OEM\key.pub $keys -Force
icacls $keys /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
New-Item -Force -Path HKLM:\SOFTWARE\OpenSSH | Out-Null
New-ItemProperty -Force -Path HKLM:\SOFTWARE\OpenSSH -Name DefaultShell -PropertyType String -Value "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" | Out-Null
Set-Service sshd -StartupType Automatic
Restart-Service sshd
New-NetFirewallRule -DisplayName 'AI CLI Hub SSH' -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow -Profile Any -ErrorAction SilentlyContinue | Out-Null
Say 'faerdig'
"""


def _hash(password: str) -> str:
    return subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=password, capture_output=True, text=True, check=True).stdout.strip()


def _cloud_init(cfg: dict[str, Any], key: str) -> dict[str, str]:
    _, locale, layout = LANGUAGES[cfg["language"]]
    user = {"name": cfg["user"], "groups": ["sudo"], "shell": "/bin/bash", "sudo": "ALL=(ALL) NOPASSWD:ALL",
            "lock_passwd": False, "ssh_authorized_keys": [key]}
    data: dict[str, Any] = {
        "hostname": cfg["name"].removeprefix(PREFIX), "users": [user], "ssh_pwauth": False,
        "chpasswd": {"expire": False, "users": [{"name": cfg["user"], "password": _hash(cfg["password"]), "type": "hash"}]},
        "package_update": True, "packages": ["git", "curl", "python3"], "runcmd": [],
    }
    if cfg["system"] == "debian":  # billedet mangler pakkerne til sprog og tastatur, så de sættes, når pakkerne er hentet
        data["packages"] += ["locales", "keyboard-configuration", "console-setup"]
        data["runcmd"].append(["sh", "-c", f"sed -i 's/^# *{locale}/{locale}/' /etc/locale.gen; locale-gen; update-locale LANG={locale}; "
                                           f"sed -i 's/^XKBLAYOUT=.*/XKBLAYOUT=\"{layout}\"/' /etc/default/keyboard; setupcon --force || true"])
    else:
        data |= {"locale": locale, "keyboard": {"layout": layout}}
    if cfg["desktop"]:
        data["packages"].append(SYSTEMS[cfg["system"]]["desktop"])
        conf = f"[daemon]\nAutomaticLoginEnable=true\nAutomaticLogin={cfg['user']}\nWaylandEnable=false\n"
        folder = "/etc/gdm3"
        target = f"{folder}/custom.conf" if cfg["system"] == "ubuntu" else f"{folder}/daemon.conf"
        data["runcmd"] += [["mkdir", "-p", folder], ["sh", "-c", f"printf %s {shlex.quote(conf)} > {target}"],
                          ["systemctl", "set-default", "graphical.target"], ["systemctl", "isolate", "graphical.target"]]
    return {"user-data": "#cloud-config\n" + json.dumps(data, ensure_ascii=False), "meta-data": json.dumps({"instance-id": cfg["name"]})}


def create_vm(mid: str, spec: dict[str, Any], later: bool = False) -> dict[str, Any]:
    """`later`: hubben selv laver den om lidt. Til kommandoer, der kører uden for hubben og kan blive stoppet."""
    system = SYSTEMS.get(str(spec.get("system")))
    if not system:
        raise ValueError("Vælg et system")
    language = spec.get("language") or "da"
    if language not in LANGUAGES:
        raise ValueError("Ukendt sprog")
    title = mm._clean(spec.get("title") or system["name"], 50) or system["name"]
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower().replace("æ", "ae").replace("ø", "oe").replace("å", "aa")).strip("-")[:28] or "vm"
    try:
        ram, disk, cpu = (int(spec.get(k) or system[k]) for k in ("ram", "disk", "cpu"))
    except (TypeError, ValueError):
        raise ValueError("Hukommelse, disk og kerner skal være hele tal")
    info = host_info(mid)
    if not info["kvm"]:
        raise ValueError("Serveren har ikke virtualisering (KVM) slået til. Slå Intel VT-x eller AMD-V til i BIOS.")
    avail = int(info["ram_free"] - info["spare"])
    if avail < 2 or not 2 <= ram <= avail:
        more = f" Der skal være mindst {2 + info['spare']} GB fri." if avail < 2 else f" Vælg højst {avail} GB."
        raise ValueError(f"Der er kun {info['ram_free']:.0f} GB ledig hukommelse.{more}")
    if not 1 <= cpu <= info["cpu"]:
        raise ValueError(f"Vælg mellem 1 og {info['cpu']} kerner")
    if not 20 <= disk <= 4000:
        raise ValueError("Disken skal være mellem 20 og 4000 GB")
    base = _path((not info["inside"] and spec.get("storage")) or (info["disks"][0]["suggest"] if info["disks"] else ""))
    holder = max((d for d in info["disks"] if (base + "/").startswith(d["path"].rstrip("/") + "/")), key=lambda d: len(d["path"]), default=None)
    if not holder:
        raise ValueError("Placeringen ligger ikke på et drev med plads til testmaskiner")
    if holder["free_gb"] < min(disk, 40) + 10:
        raise ValueError(f"Der er kun {holder['free_gb']} GB fri på {holder['path']}")
    iso = _path(spec["iso"]) if spec.get("iso") and system["family"] == "windows" else ""
    if iso and b"ja" not in _run(mid, f"test -f {shlex.quote(iso)} && echo ja || echo nej", host=True):
        raise ValueError("ISO-filen findes ikke på serveren")
    if info["inside"] and system["family"] == "windows" and not iso and spec["system"] not in vm_inside.CATALOGS:
        raise ValueError(f"{system['name']} kan ikke hentes af sig selv. Vælg din egen Windows-fil (ISO) under Flere valg.")
    name = f"{PREFIX}{slug}-{secrets.token_hex(2)}"
    cfg = {"title": title, "system": spec["system"], "family": system["family"], "system_name": system["name"], "name": name,
           "language": language, "ram": ram, "disk": disk, "cpu": cpu, "storage": f"{base}/{name.removeprefix(PREFIX)}",
           "user": "tester", "password": secrets.token_hex(6), "desktop": bool(spec.get("desktop")), "iso": iso, "created_at": int(time.time())}
    if info["inside"]:
        cfg["inside"] = True
    if later:
        _remember(mid, name, job={"action": "create", "vm": cfg, "error": ""})
    else:
        _start_job(mid, cfg, "create")
    return {"name": name}


def start_ordered() -> None:
    """Går i gang med de maskiner, en agent har bestilt fra en kommando."""
    for mid in [m["id"] for m in mm._load() if m.get("docker")]:
        for name in list(_state(mid)):
            with _jobs_lock:
                if not _jobs.get((mid, name), {"done": True})["done"]:
                    continue
            # Læses igen: en opgave, der lige er blevet færdig, fjerner først sin linje i filen og så sig selv fra _jobs.
            job = _state(mid).get(name, {}).get("job")
            if job and job["action"] == "create" and not job["error"] and _NAME_RE.match(name):
                _start_job(mid, job["vm"], "create")


def _helper(name: str) -> str:
    """Starten på en engangscontainer. Navnet er fast, så en rest fra en afbrudt opgave ikke skriver i filerne samtidig."""
    return f"docker rm -f {name}-hjaelp >/dev/null 2>&1; docker run --rm -i --name {name}-hjaelp --label {mm.HELPER_LABEL} "


def _create(mid: str, cfg: dict[str, Any], job: dict[str, Any]) -> None:
    if cfg.get("inside"):
        return _create_inside(mid, cfg, job)
    q = shlex.quote
    name, windows = cfg["name"], cfg["family"] == "windows"
    image = WIN_IMAGE if windows else LINUX_IMAGE
    key = public_key()
    # Findes containeren allerede, blev oprettelsen afbrudt. Har den været startet, skal den ikke laves forfra.
    left = _run(mid, f"docker inspect --type container --format '{{{{.State.Status}}}}' {name} 2>/dev/null || true").decode().strip()
    if left == "created":
        _run(mid, f"docker rm -f {name}")
    elif left:
        _run(mid, f"docker start {name}")
        return
    job["step"] = "Henter programmet"
    _run(mid, f"docker image inspect {image} >/dev/null 2>&1 || docker pull -q {image}", timeout=3600)
    env = {"RAM_SIZE": f"{cfg['ram']}G", "CPU_CORES": str(cfg["cpu"]), "DISK_SIZE": f"{cfg['disk']}G", "QMP": QMP_SOCK}
    mounts = [f"{cfg['storage']}:/storage", "/dev/bus/usb:/dev/bus/usb"]
    if windows:
        env |= {"VERSION": SYSTEMS[cfg["system"]]["version"], "LANGUAGE": LANGUAGES[cfg["language"]][0],
                "USERNAME": cfg["user"], "PASSWORD": cfg["password"]}
        if cfg["iso"]:
            mounts.append(f"{cfg['iso']}:/custom.iso:ro")
    else:
        job["step"] = "Henter " + cfg["system_name"]
        script = ("set -e; mkdir -p /tmp/seed; tar x -C /tmp/seed; genisoimage -quiet -output /storage/seed.iso -volid cidata -joliet -rock /tmp/seed; "
                  f"wget -nv --tries=5 --timeout=30 -O /storage/cloud.tmp {q(SYSTEMS[cfg['system']]['url'])} || {{ echo {q(cfg['system_name'] + ' kunne ikke hentes. Har serveren adgang til internettet?')} >&2; exit 1; }}; qemu-img resize -q -f qcow2 /storage/cloud.tmp {cfg['disk']}G; mv /storage/cloud.tmp /storage/cloud.qcow2")  # systemet fylder selv disken ud første gang
        _run(mid, f"{_helper(name)} -v {q(cfg['storage'] + ':/storage')} --entrypoint bash {image} -c {q(script)}", _tar(_cloud_init(cfg, key)), timeout=3600)
        mounts.append(f"{cfg['storage']}/cloud.qcow2:/boot.qcow2")
        env["DISK_SIZE"] = "1G"  # billedet laver altid også en tom disk ved siden af
        env["ARGUMENTS"] = "-drive file=/storage/seed.iso,format=raw,if=virtio,readonly=on"
    args = ["docker", "create", "--name", name, "--device", "/dev/kvm", "--device", "/dev/net/tun",
            "--device-cgroup-rule", "c 189:* rwm", "--cap-add", "NET_ADMIN", "--stop-timeout", "120", "--restart", "no"]
    for m in mounts:
        args += ["-v", m]
    # Koden står i env og label. De sendes som filer, så den ikke kan ses i serverens proceslister.
    icon = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/" + ("windows-11" if windows else "linux") + ".png"
    label = json.dumps({k: v for k, v in cfg.items() if k != "name"}, ensure_ascii=False)
    files = {"env": "".join(f"{k}={v}\n" for k, v in env.items()), "label": f"{LABEL}={label}\nnet.unraid.docker.icon={icon}\n"}
    job["step"] = "Opretter maskinen"
    _run(mid, f"umask 077; d=$(mktemp -d) && tar x -C \"$d\" && {shlex.join(args)} --env-file \"$d/env\" --label-file \"$d/label\" {image}; r=$?; rm -rf \"$d\"; exit $r", _tar(files))
    if windows:
        bat = "@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File C:\\OEM\\setup.ps1\r\n"
        _run(mid, f"docker cp - {name}:/", _tar({"oem/install.bat": bat, "oem/setup.ps1": _WIN_SETUP.replace("\n", "\r\n"), "oem/key.pub": key + "\r\n"}))
    _run(mid, f"docker start {name}")


def _create_inside(mid: str, cfg: dict[str, Any], job: dict[str, Any]) -> None:
    name = cfg["name"]
    if not vm_inside.has(name):  # ellers blev den afbrudt, efter at den var lavet
        vm_inside.check_room(cfg)  # også her: det skal ikke først vise sig, når Windows er hentet
        key, culture = public_key(), LANGUAGES[cfg["language"]][1].split(".")[0].replace("_", "-")
        say = lambda step: job.update(step=step)
        if cfg["family"] == "windows":
            vm_inside.make_windows(cfg, mid, vm_inside.answers(cfg, culture, _WIN_SETUP, key), culture, say)
        else:
            vm_inside.make_linux(cfg, mid, SYSTEMS[cfg["system"]]["url"], _cloud_init(cfg, key), say)
    job["step"] = "Starter"
    vm_inside.start(name)


def _installed(mid: str, name: str) -> bool:
    return vm_inside.installed(name) or bool(_state(mid).get(name, {}).get("installed"))


def installing() -> list[str]:
    """Dem inde i hubben, der er ved at blive installeret. En genstart ville ødelægge det."""
    return [str(vm_inside.meta(name).get("system_name") or name) for name in vm_inside.on()
            if not vm_inside.installed(name)]


# --- Styring ---

def _turn_on(mid: str, vm: dict[str, Any]) -> None:
    if vm.get("inside"):
        vm_inside.start(vm["name"])
    else:
        check_moved(vm["name"])
        _run(mid, f"docker start {_name(vm['name'])}", timeout=150)


def check_moved(name: str) -> None:
    """To, der bruger den samme disk, ødelægger den. Når en maskine er på vej ind i hubben, må den gamle container aldrig tændes."""
    if vm_inside.has(name) or vm_inside.moving(name):
        raise ValueError("Testmaskinen er flyttet ind i hubben eller på vej ind. Styr den under Testmaskiner, eller tryk på Flyt ind i hubben igen.")


def _move(mid: str, vm: dict[str, Any]) -> None:
    """Fra egen container og ind i hubben. Kun mappen med disken bruges. Den gamle container fjernes først, når maskinen er set køre herinde."""
    name, was_on = vm["name"], vm.get("on")
    if not vm_inside.has(name):
        if why := vm_inside.why_not_move(vm, _installed(mid, name)):
            raise ValueError(why)
        _run(mid, f"docker update --restart no {name} >/dev/null && docker stop -t 120 {name} >/dev/null && [ \"$(docker inspect --type container --format '{{{{.State.Running}}}}' {name})\" = false ]", timeout=150)
        try:
            vm_inside.take_over(name, vm, mid)
            vm_inside.start(name)
            limit = time.monotonic() + WAKE
            while not _guest_ready(mid, (live := vm_inside.state(name))):
                if live["state"] != "running":
                    raise RuntimeError(live["error"] or "Den slukkede, mens den startede")
                if time.monotonic() > limit:
                    raise RuntimeError("Den startede, men svarede ikke")
                time.sleep(3)
            vm_inside.settle(name)
        except Exception as exc:
            vm_inside.give_back(name)
            if was_on:
                _run(mid, f"docker start {name}", timeout=150)
            raise RuntimeError(f"Den kunne ikke flytte ind, så den kører som før i sin egen container. {exc}")
    if not was_on:
        vm_inside.stop(name)
    try:  # uden -v og -f: disken bliver, og en container, der mod forventning kører, røres ikke
        _run(mid, f"! docker inspect --type container {name} >/dev/null 2>&1 || docker rm {name} >/dev/null")
    except RuntimeError as exc:
        raise RuntimeError(f"Den kører nu inde i hubben, men den gamle container {name} kunne ikke fjernes. Fjern den selv i Docker, men ikke dens mappe. {exc}")


def _do_inside(mid: str, vm: dict[str, Any], action: str) -> None:
    name = _name(vm["name"])
    if action in ("stop", "restart"):
        vm_inside.stop(name)
    if action in ("start", "restart"):
        _turn_on(mid, vm)
    if action == "delete":
        vm_inside.delete(name)
        _forget(mid, name)
    if action not in ("save", "reset"):
        return
    # Den, der var slukket, skal også være det bagefter.
    was_on = vm.get("on", vm.get("state") == "running")
    vm_inside.stop(name)
    try:
        (vm_inside.save if action == "save" else vm_inside.reset)(name)
    finally:
        if was_on:
            _turn_on(mid, vm)


def vm_action(mid: str, name: str, action: str) -> None:
    """Handling fra kommandoen `testmaskine`. Venter, til den er færdig."""
    _action(mid, _vm(mid, name), action)


def _action(mid: str, vm: dict[str, Any], action: str) -> None:
    with changing(mid, _name(vm["name"]), action):
        _do(mid, vm, action)


def _do(mid: str, vm: dict[str, Any], action: str) -> None:
    name = _name(vm["name"])
    if action == "move":
        return _move(mid, vm)
    if vm.get("inside"):
        return _do_inside(mid, vm, action)
    if action != "stop":
        check_moved(name)
    if action in ("start", "stop", "restart"):
        _run(mid, f"docker {action} {name}", timeout=150)
        return
    # Den, der var slukket, skal også være det bagefter.
    start = f"docker start {name}" if vm.get("on", vm.get("state") == "running") else "true"
    image = WIN_IMAGE if vm["family"] == "windows" else LINUX_IMAGE
    helper = f"{_helper(name)} -v {shlex.quote(vm['storage'] + ':/s')} --entrypoint bash {image} -c "
    if action == "save":
        # Kopien laves færdig, før den gamle fjernes. Fejler den, f.eks. fordi disken er fuld, bliver den gamle liggende.
        script = ("set -e; rm -rf /s/.ren-ny; trap 'rm -rf /s/.ren-ny' EXIT; mkdir /s/.ren-ny; shopt -s nullglob dotglob; "
                  "for f in /s/*; do [ -f \"$f\" ] || continue; case \"$f\" in *.iso) continue;; esac; cp --reflink=auto --sparse=always -p \"$f\" /s/.ren-ny/; done; "
                  "sync; rm -rf /s/.ren; mv /s/.ren-ny /s/.ren")
        _run(mid, f"docker stop {name}", timeout=150)
        try:
            _run(mid, helper + shlex.quote(script), timeout=1800)
            _remember(mid, name, saved=True)
        finally:
            _run(mid, start)
    elif action == "reset":
        _run(mid, helper + shlex.quote("test -d /s/.ren || { echo 'Gem først en ren tilstand' >&2; exit 1; }"))
        _run(mid, f"docker stop {name}", timeout=150)
        try:
            # Først en hel kopi ved siden af. Går det galt, er maskinens egen disk ikke rørt. Skiftet bagefter tager et øjeblik.
            _run(mid, helper + shlex.quote("set -e; rm -rf /s/.tilbage; trap '[ -e /s/.tilbage/.hel ] || rm -rf /s/.tilbage' EXIT; mkdir /s/.tilbage; "
                                           "cp --reflink=auto --sparse=always -a /s/.ren/. /s/.tilbage/; sync; touch /s/.tilbage/.hel"), timeout=1800)
            _run(mid, helper + shlex.quote("set -e; cd /s/.tilbage; rm .hel; shopt -s nullglob dotglob; for f in *; do mv -f \"$f\" /s/; done; cd /s; rmdir .tilbage"))
        finally:
            _run(mid, f"docker rm -f {name}-hjaelp >/dev/null 2>&1; {start}")  # en kopi, der stadig kører, må ikke skrive videre
    elif action == "delete":
        parent, leaf = vm["storage"].rsplit("/", 1)
        if leaf != name.removeprefix(PREFIX):
            raise ValueError("Mappen passer ikke til testmaskinen, så den slettes ikke")
        # Billedet findes først, for uden det kan disken ikke fjernes bagefter. Er intet lavet endnu, er der heller ingen disk.
        _run(mid, f"img=$(docker inspect --type container --format '{{{{.Image}}}}' {name} 2>/dev/null | head -1); "
                  f"[ -n \"$img\" ] || img=$(docker image inspect --format '{{{{.Id}}}}' {image} 2>/dev/null | head -1); [ -n \"$img\" ] || exit 0; "
                  f"docker rm -f {name}-hjaelp >/dev/null 2>&1; ! docker inspect --type container {name} >/dev/null 2>&1 || docker rm -f {name} >/dev/null || exit 1; "
                  f"docker run --rm --label {mm.HELPER_LABEL} -v {shlex.quote(parent + ':/p')} --entrypoint rm \"$img\" -rf {shlex.quote('/p/' + leaf)}", timeout=450)
        _forget(mid, name)
    else:
        raise ValueError("Ukendt handling")


def terminal_command(mid: str, name: str) -> tuple[str, str]:
    return _vm(mid, name)["title"], shlex.join(["testmaskine", "terminal", name])


def terminal(mid: str, name: str) -> int:
    """En terminal i maskinen. Den tæller som brugt, til der ikke er sket noget i den længe."""
    with Use(mid, name) as use:
        wake(mid, name)
        signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl+C hører til maskinen
        proc = subprocess.Popen([*mm.SSH_ENV, "ssh", "-t", *_guest_opts(mid, name), f"{_vm(mid, name)['user']}@{name}"])
        begun = time.time()
        while True:
            try:
                return proc.wait(20)
            except subprocess.TimeoutExpired:
                tty = os.fstat(0)
                if time.time() - max(begun, tty.st_atime, tty.st_mtime) < FORGOTTEN:
                    use.touch()
                else:
                    use.rest()


def login(mid: str, name: str) -> dict[str, str]:
    vm = _vm(mid, name)
    return {"user": vm["user"], "password": vm["password"]}


def relay_command(mid: str, name: str, port: int, guest: bool = False) -> list[str]:
    """Kommando, hvis ind- og uddata er en forbindelse til containeren (skærmen) eller til selve maskinen."""
    if not guest and vm_inside.has(name):
        return vm_inside.screen_command(name)
    inner = f"exec nc -q 1 127.0.0.1 {int(port)} # {_MARK}"
    if guest:
        # Maskinens egen adresse står i DHCP-serverens opsætning inde i containeren.
        inner = ("ip=$(cat /var/lib/misc/dnsmasq.leases 2>/dev/null | awk '{print $3; exit}'); "
                 "[ -n \"$ip\" ] || ip=$(tr '\\0' '\\n' < /proc/$(pgrep -o dnsmasq)/cmdline | sed -n 's/^--dhcp-range=\\([0-9.]*\\).*/\\1/p' | head -1); "
                 f"exec nc -q 1 \"$ip\" {int(port)}")
    return mm.argv(_host(mid), f"exec docker exec -i {_name(name)} bash -c {shlex.quote(inner)}", docker=True, mux=True)


def _guest_opts(mid: str, name: str) -> list[str]:
    if vm_inside.has(name) or vm_inside.moving(name):  # porten findes kun inde i hubben. 1: den er slukket, og så siger ssh det med det samme.
        way = ["-o", f"HostName={vm_inside.LOCAL}", "-o", f"Port={vm_inside.port(name) or 1}"]
    else:
        way = ["-o", "ProxyCommand=" + shlex.join(relay_command(mid, name, 22, guest=True)).replace("%", "%%")]
    return ["-o", f"IgnoreUnknown={_MARK}", "-i", str(KEY_FILE), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
            "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={KNOWN_HOSTS}", "-o", f"HostKeyAlias={name}", *way]


def guest_exec(mid: str, name: str, command: str, timeout: int = 120, vm: dict[str, Any] | None = None, data: bytes = b"") -> dict[str, Any]:
    """Kører en kommando i maskinen (PowerShell på Windows, bash på Linux)."""
    vm = vm or _vm(mid, name)
    if vm["family"] == "windows":
        remote = mm._powershell(command)
    else:
        remote = "bash -lc " + shlex.quote(command)
    proc = subprocess.Popen([*mm.SSH_ENV, "ssh", *_guest_opts(mid, name), f"{vm['user']}@{name}", remote], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        raw = proc.communicate(data, timeout)[0]
    except subprocess.TimeoutExpired:
        mm.stop_process(proc)
        proc.stdout.close()
        raise RuntimeError(f"Kommandoen blev ikke færdig på {timeout} sekunder")
    out = raw.decode("utf-8", "replace")
    if proc.returncode == 255:
        raise RuntimeError("Maskinen svarer ikke endnu. Installationen kan stadig være i gang. " + out.strip()[-200:])
    return {"code": proc.returncode, "output": out[-200_000:]}


def guest_copy(mid: str, name: str, source: str, target: str, fetch: bool = False, timeout: int = 1800) -> None:
    vm = _vm(mid, name)
    remote = f"{vm['user']}@{name}:{source if fetch else target}"
    near = lambda p: p if p.startswith(("/", "./", "../")) else f"./{p}"  # et navn med - eller : foran må ikke læses som andet end en fil
    pair = [remote, near(target)] if fetch else [near(source), remote]
    proc = subprocess.run(["scp", "-r", "-q", *_guest_opts(mid, name), *pair], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[-400:] or "Filen kunne ikke kopieres")


_QMP_CLIENT = r"""
import base64, json, os, socket, sys
s = socket.socket(socket.AF_UNIX); s.settimeout(20); s.connect(sys.argv[1]); f = s.makefile("rw")
json.loads(f.readline())
def call(c):
    f.write(json.dumps(c) + "\n"); f.flush()
    while True:
        r = json.loads(f.readline())
        if "return" in r or "error" in r: return r
call({"execute": "qmp_capabilities"})
out = [call(c) for c in json.loads(base64.b64decode(sys.argv[2]))]
png = ""
if sys.argv[3:]:
    try:
        png = base64.b64encode(open(sys.argv[3], "rb").read()).decode()
    finally:
        try:
            os.unlink(sys.argv[3])
        except OSError:
            pass
print(json.dumps({"out": out, "png": png}))
"""


def qmp(mid: str, name: str, commands: list[dict[str, Any]], read_file: str = "") -> dict[str, Any]:
    if vm_inside.has(name):
        try:
            res = {"out": vm_inside.qmp(name, commands), "png": ""}
        except OSError:
            raise RuntimeError("Testmaskinen er slukket, eller den svarer ikke")
    else:
        res = _qmp_docker(mid, name, commands, read_file)
    for item in res["out"]:
        if "error" in item:
            raise RuntimeError(item["error"].get("desc", "Maskinen afviste handlingen"))
    return res


def _qmp_docker(mid: str, name: str, commands: list[dict[str, Any]], read_file: str) -> dict[str, Any]:
    payload = base64.b64encode(json.dumps(commands).encode()).decode()
    raw = _run(mid, f"docker exec -i {_name(name)} python3 - {QMP_SOCK} {payload} {read_file}", _QMP_CLIENT.encode())
    return json.loads(raw)


def screenshot(mid: str, name: str) -> bytes:
    if vm_inside.has(name):
        try:
            return vm_inside.screenshot(name)
        except OSError:
            raise RuntimeError("Testmaskinen er slukket, eller den svarer ikke")
    tmp = "/run/aihub-screen.png"
    res = qmp(mid, name, [{"execute": "screendump", "arguments": {"filename": tmp, "format": "png"}}], tmp)
    return base64.b64decode(res["png"])


def click(mid: str, name: str, x: int, y: int, button: str = "left", double: bool = False) -> None:
    if button not in ("left", "right", "middle"):
        raise ValueError("Ukendt museknap")
    shot = screenshot(mid, name)
    try:
        width, height = struct.unpack(">II", shot[16:24])
    except struct.error:
        raise RuntimeError("Skærmbilledet kunne ikke læses")
    if width <= 1 or height <= 1:
        raise RuntimeError(f"Skærmen er ikke klar ({width}x{height})")
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError(f"Punktet ligger uden for skærmen ({width}x{height})")
    move = [{"type": "abs", "data": {"axis": a, "value": int(v * 32767 / (size - 1))}} for a, v, size in (("x", x, width), ("y", y, height))]
    events = [move]
    for _ in range(2 if double else 1):
        events += [[{"type": "btn", "data": {"down": down, "button": button}}] for down in (True, False)]
    qmp(mid, name, [{"execute": "input-send-event", "arguments": {"events": e}} for e in events])


def press(mid: str, name: str, combo: str) -> None:
    """Tryk en tast eller kombination, f.eks. `ret`, `ctrl-alt-delete` eller `meta_l-r`."""
    keys = combo.split("-")
    if not keys or not all(re.fullmatch(r"[a-z0-9_]{1,20}", k) for k in keys):
        raise ValueError("Ugyldig tast")
    qmp(mid, name, [{"execute": "send-key", "arguments": {"keys": [{"type": "qcode", "data": k} for k in keys]}}])


def run_visible(mid: str, name: str, command: str, keep_focus: bool = False, task: str = "aihub-synlig") -> None:
    """Starter et program på maskinens skrivebord, så det kan ses og klikkes på.

    `keep_focus`: PowerShells eget skjulte vindue må ikke tage markøren fra det vindue, der er i brug (Windows).
    """
    vm = _vm(mid, name)
    if vm["family"] == "windows":
        enc = base64.b64encode(command.encode("utf-16-le")).decode()
        program, first = ("conhost.exe", "--headless powershell.exe ") if keep_focus else ("powershell.exe", "")
        script = (f"$a = New-ScheduledTaskAction -Execute '{program}' -Argument '{first}-NoProfile -WindowStyle Hidden -EncodedCommand {enc}'; "
                  f"$p = New-ScheduledTaskPrincipal -UserId '{vm['user']}' -LogonType Interactive -RunLevel Highest; "
                  f"Register-ScheduledTask -Force -TaskName {task} -Action $a -Principal $p | Out-Null; Start-ScheduledTask {task}")
    else:
        script = f"DISPLAY=:0 XAUTHORITY=/run/user/$(id -u)/gdm/Xauthority nohup setsid bash -lc {shlex.quote(command)} >/tmp/aihub-synlig.log 2>&1 &"
    res = guest_exec(mid, name, script, vm=vm)
    if res["code"]:
        raise RuntimeError(res["output"][-400:])


_TTY_TYPE = """import fcntl, sys, termios
tty = open("/dev/" + open("/sys/class/tty/tty0/active").read().strip(), "wb", buffering=0)
for b in sys.stdin.buffer.read(): fcntl.ioctl(tty, termios.TIOCSTI, bytes([b]))"""


# SendKeys taber tegn som ^ og ~ på et dansk tastatur. Her sendes hvert tegn, som det er.
_WIN_TYPE = """using System; using System.Runtime.InteropServices;
public static class AiHubTekst {
  [StructLayout(LayoutKind.Sequential)] struct Key { public ushort vk, scan; public uint flags, time; public IntPtr extra; public long fill; }
  [StructLayout(LayoutKind.Sequential)] struct Input { public uint type; public Key key; }
  [DllImport("user32.dll")] static extern uint SendInput(uint n, Input[] list, int size);
  public static void Skriv(string text) {
    foreach (char c in text) {
      bool named = c == '\\n' || c == '\\t';
      var down = new Input { type = 1, key = new Key { vk = (ushort)(named ? (c == '\\n' ? 13 : 9) : 0), scan = (ushort)(named ? 0 : c), flags = named ? 0u : 4u } };
      var up = down; up.key.flags |= 2;
      SendInput(2, new[] { down, up }, Marshal.SizeOf(typeof(Input)));
      System.Threading.Thread.Sleep(15);
    }
  }
}"""


def type_text(mid: str, name: str, text: str) -> None:
    """Skriver på skærmen. Teksten kan være en kode, så den sendes uden om alle kommandolinjer."""
    vm = _vm(mid, name)
    if vm["state"] != "running" or not text:
        raise ValueError("Start maskinen først" if text else "Skriv en tekst")
    task = f"aihub-tekst-{secrets.token_hex(4)}"
    wait = 90 + len(text) // 20
    if vm["family"] == "windows":
        # Det hele sendes som en fil: en kommandolinje på Windows er for kort til koden, og teksten skal ikke stå i den.
        save = f"[IO.File]::WriteAllText(\"$env:USERPROFILE\\.{task}\", [Console]::In.ReadToEnd())"
        show = f"$f = \"$env:USERPROFILE\\.{task}\"; try {{ Invoke-Expression ([IO.File]::ReadAllText($f)) }} finally {{ Remove-Item $f }}"
        finish = (f"$f = \"$env:USERPROFILE\\.{task}\"; for ($i = 0; $i -lt {wait * 5} -and (Test-Path $f); $i++) {{ Start-Sleep -Milliseconds 200 }}; "
                  f"Unregister-ScheduledTask {task} -Confirm:$false -ErrorAction SilentlyContinue; if (Test-Path $f) {{ Remove-Item $f; exit 1 }}")
        code = base64.b64encode(text.replace("\r", "").encode()).decode()
        data = f"Add-Type @'\n{_WIN_TYPE}\n'@\n[AiHubTekst]::Skriv([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{code}')))".encode()
    elif not vm.get("desktop"):
        res = guest_exec(mid, name, f"sudo python3 -c {shlex.quote(_TTY_TYPE)}", vm=vm, data=text.encode())
        if res["code"]:
            raise RuntimeError(res["output"][-400:])
        return
    else:
        save = f"umask 077; cat > ~/.{task}"
        show = f"command -v xdotool >/dev/null || (sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xdotool); xdotool type --delay 20 --file ~/.{task}; rm -f ~/.{task}"
        finish = f"i=0; while [ -e ~/.{task} ] && [ $i -lt {wait * 5} ]; do sleep 0.2; i=$((i+1)); done; [ ! -e ~/.{task} ] || {{ rm -f ~/.{task}; exit 1; }}"
        data = text.encode()
    res = guest_exec(mid, name, save, vm=vm, data=data)
    if res["code"]:
        raise RuntimeError(res["output"][-400:])
    run_visible(mid, name, show, keep_focus=True, task=task)
    # Vent, til det er skrevet, så det næste tryk ikke kommer midt i teksten.
    if guest_exec(mid, name, finish, vm=vm, timeout=wait + 30)["code"]:
        raise RuntimeError("Teksten blev ikke skrevet. Er der logget ind på skærmen?")


# --- USB ---

def usb_devices(mid: str) -> list[dict[str, Any]]:
    script = ("for d in /sys/bus/usb/devices/*; do [ -f $d/idVendor ] || continue; [ \"$(cat $d/bDeviceClass)\" = 09 ] && continue; "
              "drv=$(for i in $d/*:*/driver; do [ -e $i ] && basename $(readlink -f $i); done | sort -u | tr '\\n' ' '); "
              "clean() { tr '\\t\\r\\n' '   ' 2>/dev/null; }; "
              "printf '%s\\t%s\\t%s\\t%s\\t%s\\t%s\\t%s\\n' \"$(printf %s \"${d##*/}\" | clean)\" \"$(cat $d/idVendor | clean)\" \"$(cat $d/idProduct | clean)\" "
              "\"$(cat $d/manufacturer 2>/dev/null | clean)\" \"$(cat $d/product 2>/dev/null | clean)\" \"$(printf %s \"$drv\" | clean)\" \"$(readlink -f $d | grep -c vhci)\"; done")
    items = []
    for line in _run(mid, script, host=True).decode("utf-8", "replace").splitlines():
        parts = line.split("\t", 6)
        if len(parts) != 7:
            continue
        port, vid, pid, maker, product, drivers, remote = (p.strip() for p in parts)
        items.append({"port": port, "vendor": vid, "product": pid, "name": " ".join(x for x in (maker, product) if x) or f"USB {vid}:{pid}",
                      "drivers": drivers.split(), "remote": remote != "0"})
    return items


def usb_attached(mid: str, name: str) -> list[str]:
    out = qmp(mid, name, [{"execute": "qom-list", "arguments": {"path": "/machine/peripheral"}}])["out"][0]["return"]
    return [i["name"].removeprefix("aihubusb").replace("_", ".") for i in out if i["name"].startswith("aihubusb")]


def vm_usb_devices(mid: str, name: str, address: str = "") -> dict[str, Any]:
    """USB-enheder på værten (og evt. delt USB/IP-adresse) samt hvilke der er tilsluttet testmaskinen."""
    vm = _vm(mid, name)
    if vm.get("inside"):
        return {"supported": False, "reason": vm_inside.NO_USB, "attached": [], "devices": []}
    devices = usb_devices(mid)
    attached = usb_attached(mid, name) if vm["state"] == "running" else []
    attached_set = set(attached)
    out: dict[str, Any] = {
        "supported": True,
        "attached": attached,
        "devices": [{**d, "attached": d["port"] in attached_set} for d in devices],
    }
    if address:
        out["remote"] = remote_usb(mid, address)
    return out


def usb_connect(mid: str, name: str, port: str, on: bool, force: bool = False) -> None:
    if not re.fullmatch(r"\d+-\d+(\.\d+)*", port):
        raise ValueError("Ugyldig USB-port")
    vm = _vm(mid, name)
    if vm.get("inside"):
        raise ValueError(vm_inside.NO_USB)
    if vm["state"] != "running":
        raise ValueError("Start testmaskinen først")
    dev_id = "aihubusb" + port.replace(".", "_")
    if not on:
        qmp(mid, name, [{"execute": "device_del", "arguments": {"id": dev_id}}])
        return
    dev = next((d for d in usb_devices(mid) if d["port"] == port), None)
    if not dev:
        raise ValueError("USB-enheden er ikke tilsluttet")
    if dev["drivers"] and not dev["remote"] and not force:
        raise ValueError(f"{dev['name']} bruges af serveren ({', '.join(dev['drivers'])}). Den holder op med at virke dér, mens testmaskinen har den.")
    bus, hostport = port.split("-", 1)
    qmp(mid, name, [{"execute": "device_add", "arguments": {"driver": "usb-host", "id": dev_id, "hostbus": int(bus), "hostport": hostport}}])


def usb_disconnect(mid: str, name: str, port: str) -> None:
    """Afbryder en USB-enhed fra testmaskinen."""
    usb_connect(mid, name, port, on=False)


def _usbip(mid: str, command: str) -> str:
    build = f"docker image inspect {USBIP_IMAGE} >/dev/null 2>&1 || printf 'FROM debian:stable-slim\\nRUN apt-get update && apt-get install -y --no-install-recommends usbip && rm -rf /var/lib/apt/lists/*\\n' | docker build -q -t {USBIP_IMAGE} - >/dev/null"
    _run(mid, "modprobe vhci-hcd", host=True)
    return _run(mid, f"{build}; docker run --rm --privileged --net host {USBIP_IMAGE} {command}", timeout=180).decode("utf-8", "replace")


def _address(address: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,120}", address or ""):
        raise ValueError("Ugyldig adresse")
    return address


def remote_usb(mid: str, address: str) -> list[dict[str, str]]:
    """USB-enheder, som en pc deler med USB/IP (usbipd på Windows)."""
    out = _usbip(mid, f"usbip list -r {_address(address)}")
    return [{"busid": m.group(1), "name": m.group(2).strip()} for m in re.finditer(r"^\s*(\d+-[\d.]+)\s*:\s*(.+)$", out, re.M)]


def remote_usb_attach(mid: str, address: str, busid: str) -> dict[str, Any]:
    if not re.fullmatch(r"\d+-\d+(\.\d+)*", busid):
        raise ValueError("Ugyldig enhed")
    before = {d["port"] for d in usb_devices(mid)}
    _usbip(mid, f"usbip attach -r {_address(address)} -b {busid}")
    for _ in range(20):
        new = [d for d in usb_devices(mid) if d["remote"] and d["port"] not in before]
        if new:
            return new[0]
        time.sleep(0.5)
    raise RuntimeError("Enheden blev delt, men dukkede ikke op på serveren")


# --- Til agenterne ---

SKILL_ID = "testmaskine"


def sync_agent_skill() -> None:
    """Skillen findes kun, når der er en maskine med Docker at køre testmaskiner på."""
    prompt = """Du kan afprøve ting på rigtige Windows- og Linux-maskiner i stedet for på brugerens pc. Brug kommandoen `testmaskine` i hubben:

- `testmaskine list` viser maskinerne, og om de er klar.
- `testmaskine install windows` eller `testmaskine install linux`, når den, du mangler, ikke er på listen. Den siger, hvad du skal spørge brugeren om. Først når brugeren har sagt ja, skriver du det samme med `--ja`.
- `testmaskine wait <navn> [sekunder]` venter, til en ny maskine er installeret. Er den ikke klar, når tiden er gået, så skriv det til brugeren, eller lav noget andet imens, og vent igen.
- `testmaskine exec <navn> "<kommando>"` kører PowerShell på Windows og bash på Linux.
- `testmaskine put <navn> <lokal fil> <mål>` og `testmaskine get <navn> <fil> <lokal mappe>` kopierer.
- `testmaskine open <navn> "<program>"` starter et program synligt på skrivebordet.
- `testmaskine screenshot <navn> <fil.png>` tager et skærmbillede. Se på det, før du klikker.
- `testmaskine click <navn> <x> <y> [left|right] [double]`, `testmaskine type <navn> "<tekst>"` og `testmaskine key <navn> <tast>` (f.eks. `ret`, `alt-f4`).
- `testmaskine usb <navn>`, `testmaskine usb-connect <navn> <port> [--force]` og `testmaskine usb-disconnect <navn> <port>` styrer USB-enheder på testmaskiner i egen container.
- `testmaskine stop <navn>` slukker den, når du er færdig. Har en anden lige brugt den, bliver den tændt og slukker selv senere. Så skal du ikke gøre mere. Brug kun `--force`, hvis brugeren beder om at få den slukket nu.
- `testmaskine start|save|reset <navn>`. `save` gemmer den nuværende tilstand som ren, `reset` går tilbage til den.

Testmaskinerne skal kun være tændt, mens de bliver brugt:
- Du behøver ikke at starte den først. Er den slukket, tænder den af sig selv, når du bruger en af kommandoerne. Det kan tage et par minutter.
- Sluk den altid med `testmaskine stop <navn>`, når du er færdig, også hvis noget gik galt. Lad den kun være tændt, hvis den allerede var tændt, da du begyndte, eller brugeren selv vil se på den.
- @@SLUK@@ En maskine kan have sin egen tid. `testmaskine list` viser tiden for hver. Det, du sætter i gang i baggrunden på den, tæller ikke med. Kør lange ting direkte: `testmaskine exec <navn> "<kommando>" <sekunder>` venter så længe, du skriver (ellers 600).
- Et program eller en webside prøves hurtigere med `proeverum`. Skal prøven have sin egen container, så kør Docker inde i Linux-testmaskinen. Lav aldrig en container på serveren til en prøve.

Regler:
- Spørg brugeren, før du bruger `save` eller `reset`: `save` overskriver den gemte tilstand, og `reset` sletter alt nyt på maskinen.
- Installer aldrig en maskine uden et ja fra brugeren, og foreslå det kun, når opgaven ikke kan prøves ordentligt af uden. Den, der er der, bliver brugt igen næste gang. Slet kun en maskine, når brugeren beder om det. Det sker i hubben under Maskiner.
- USB-enheder kan ikke bruges på testmaskiner, der kører inde i hubben. Skal en rigtig USB-enhed prøves, så sig det til brugeren.
- Læg aldrig brugerens adgangskoder eller nøgler på en testmaskine."""
    minutes = common_idle()
    off = (f"Den slukker normalt selv, når den ikke har været brugt i {idle_text(minutes)}, og allerede efter {idle_text(min(minutes, AGENT_IDLE // 60))}, når kun agenter har brugt den." if minutes
           else "Brugeren har valgt, at testmaskiner normalt ikke slukker selv, så husk det.")
    prompt = prompt.replace("@@SLUK@@", off)
    description = "Brug når noget skal afprøves på Windows eller Linux, f.eks. en app eller en installation."
    mm.sync_skill(SKILL_ID, "Testmaskiner", description, prompt if any(m.get("docker") for m in mm._load()) or mm.local_available() else "")


def _all_vms(probe: bool) -> list[dict[str, Any]]:
    """Testmaskinerne på alle servere. En server, der er slukket, må ikke spærre for de andre."""
    found = []
    for m in mm._load():
        if m.get("docker"):
            try:
                found += list_vms(m["id"], probe=probe, wait=20)
            except RuntimeError as exc:
                print(f"{m['name']}: {exc}", file=sys.stderr)
    return found


def _find(name: str) -> tuple[str, str]:
    vms = _all_vms(probe=False)
    full = lambda vm: f"{vm['host']}/{vm['name']}"
    # Navnet går forud for titlen, og to maskiner kan hedde det samme
    for same in (lambda vm: name in (full(vm), vm["name"], vm["name"].removeprefix(PREFIX)), lambda vm: name == vm.get("title")):
        found = [vm for vm in vms if same(vm)]
        if len(found) > 1:
            raise ValueError(f"Flere testmaskiner hedder {name}. Skriv en af dem sådan: {', '.join(map(full, found))}")
        if found:
            return found[0]["host"], found[0]["name"]
    raise ValueError(f"Fandt ikke testmaskinen {name}")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print("testmaskine list | install | wait | exec | put | get | open | screenshot | click | type | key | usb | usb-connect | usb-disconnect | start | stop | save | reset")
        return 0
    cmd, *rest = argv
    if cmd == "list":
        for vm in _all_vms(probe=True):
            idle = _idle(_state(vm["host"]).get(vm["name"], {}))
            off = f"slukker efter {idle_text(idle)} uden brug" if idle else "slukker ikke selv"
            print(f"{vm['name']}\t{vm.get('title')}\t{vm.get('system_name', '')}\t{vm['state']}\t{'klar' if vm['ready'] else 'ikke klar'}\t{off}")
        return 0
    if cmd in ("install", "wait"):
        return _install(cmd, rest)
    mid, name = _find(rest[0])
    args = rest[1:]
    if cmd == "terminal":
        return terminal(mid, name)
    if cmd in ("exec", "put", "get", "open", "screenshot", "click", "type", "key"):
        with Use(mid, name):
            wake(mid, name, guest=cmd not in ("screenshot", "click", "key"))
            return _do_command(cmd, mid, name, args)
    if cmd in ("usb", "usb-connect", "usb-disconnect"):
        return _usb_command(cmd, mid, name, args)
    if cmd == "stop":
        if why := stop_if_free(mid, name, "--force" in args):
            print(why)
    elif cmd in ("start", "save", "reset"):
        vm_action(mid, name, cmd)
    else:
        raise ValueError(f"Ukendt kommando: {cmd}")
    return 0


def _install(cmd: str, args: list[str]) -> int:
    from app import test_setup

    if cmd == "wait":
        ready = test_setup.wait(args[0], min(3600, int(args[1])) if len(args) > 1 else 540, lambda step: print(step, flush=True))
        print("Den er klar." if ready else f"Den er ikke klar endnu. Vent igen med: testmaskine wait {args[0]}")
        return 0 if ready else 75
    family = test_setup.family_of(args[0])
    have = test_setup._existing(family)
    if not have and "--ja" not in args:
        print(test_setup.question(family))
        return 0
    made = test_setup.install(family, later=True)
    print(f"Den findes allerede: {made['name']}" if not made["new"] else f"{made['name']} bliver installeret nu. Følg den med: testmaskine wait {made['name']}")
    return 0


def _do_command(cmd: str, mid: str, name: str, args: list[str]) -> int:
    if cmd == "exec":
        res = guest_exec(mid, name, args[0], timeout=int(args[1]) if len(args) > 1 else 600)
        print(res["output"], end="")
        return res["code"]
    if cmd in ("put", "get"):
        guest_copy(mid, name, args[0], args[1], fetch=cmd == "get")
    elif cmd == "open":
        run_visible(mid, name, args[0])
    elif cmd == "screenshot":
        Path(args[0]).write_bytes(screenshot(mid, name))
    elif cmd == "click":
        click(mid, name, int(args[0]), int(args[1]), "right" if "right" in args else "left", "double" in args)
    elif cmd == "type":
        type_text(mid, name, args[0])
    elif cmd == "key":
        press(mid, name, args[0])
    return 0


def _usb_command(cmd: str, mid: str, name: str, args: list[str]) -> int:
    if vm_inside.has(name):
        raise ValueError(vm_inside.NO_USB)
    if cmd == "usb" and args and args[0] in ("connect", "disconnect"):
        cmd, args = f"usb-{args[0]}", args[1:]
    if cmd == "usb":
        address = ""
        if "--remote" in args:
            at = args.index("--remote")
            address = args[at + 1]
        info = vm_usb_devices(mid, name, address=address)
        for d in info["devices"]:
            state = "tilsluttet" if d["attached"] else "ledig"
            drv = ",".join(d["drivers"]) or "-"
            print(f"{d['port']}\t{d['vendor']}:{d['product']}\t{d['name']}\t{state}\t{drv}")
        for r in info.get("remote") or []:
            print(f"remote:{r['busid']}\t{r['name']}")
        if not info["devices"] and not info.get("remote"):
            print("Ingen USB-enheder fundet.")
        return 0
    force = "--force" in args
    clean = [a for a in args if a != "--force"]
    if cmd == "usb-connect":
        if "--remote" in clean:
            at = clean.index("--remote")
            address, busid = clean[at + 1], clean[at + 2]
        else:
            port = clean[0]
        with Use(mid, name):
            wake(mid, name, guest=False)
            if "--remote" in clean:  # først når maskinen er tændt, ellers bliver enheden hængende på serveren
                port = remote_usb_attach(mid, address, busid)["port"]
            usb_connect(mid, name, port, on=True, force=force)
        print(f"Tilsluttet USB {port} til {name}.")
        return 0
    if cmd == "usb-disconnect":
        port = clean[0]
        usb_disconnect(mid, name, port)
        print(f"Afbrudt USB {port} fra {name}.")
        return 0
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, ValueError, KeyError, IndexError, OSError) as exc:
        print(f"Fejl: {exc}", file=sys.stderr)
        sys.exit(1)
