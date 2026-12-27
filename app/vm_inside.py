"""Testmaskiner, der kører inde i hubbens egen container: QEMU som en almindelig proces, uden særlige rettigheder ud over /dev/kvm.

app/vms.py bestemmer, hvornår de tænder og slukker. Her ligger, hvordan. En maskine er en mappe i VMS med en maskine.json.
Intet huskes i hukommelsen: hubben, dens næste udgave og agenternes kommandoer finder en tændt maskine igen gennem filerne i RUN.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape

from app import machines_manager as mm
from app import ram_guard

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
MOUNT = Path("/vms")
VMS = MOUNT if os.path.ismount(MOUNT) else DATA_DIR / "testmaskiner"
VMS_HOST = os.environ.get("AI_HUB_VMS_HOST", "").rstrip("/")  # hvor /vms ligger på selve serveren
RUN = Path(os.environ.get("AI_HUB_RUN_DIR", "/run/ai-hub")) / "vms"
CLOSING = RUN / ".lukker"  # supervisor.py bruger samme navn
KVM = Path("/dev/kvm")
GUARD = Path("/usr/local/lib/aihub-vmnet.so")  # vmnet.c: uden den kan en testmaskine nå det, der kun lytter inde i hubben
OVMF = Path("/usr/share/OVMF")
PREFIX = "aihub-vm-"
META, MOVING = "maskine.json", ".flytter"
SPARE_CORES = 4  # så mange kerner er altid til hubben og agenterne
SPARE_RAM = 3  # GB
# Ikke 127.0.0.1: Tailscale sender kald fra andre enheder videre til den adresse, og så kunne de nå testmaskinen uden om hubbens login.
LOCAL = "127.0.0.2"
NO_USB = "USB virker ikke på testmaskiner, der kører inde i hubben. Hubben har med vilje ikke adgang til serverens USB-stik."
# Microsofts egne lister over Windows. Server 2025 står ikke i dem.
CATALOGS = {"win11": 2156292, "win10": 841361}
_LEAF_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,40}\Z")


def usable() -> bool:
    """Om hubben selv kan køre testmaskiner."""
    return KVM.exists() and GUARD.is_file() and bool(shutil.which("qemu-system-x86_64"))


def here(mid: str) -> bool:
    """Om det er på denne maskine, hubben selv kører. Spørges kun én gang, så længe containeren er den samme."""
    machine, own = mm._get(mid), mm._own_container_id()
    if mm.is_local(machine):
        return True
    if not own or not machine.get("docker"):
        return False
    file, key = RUN.with_name("vms-her.json"), [own, machine.get("ssh", ""), machine.get("port")]
    try:
        known = json.loads(file.read_text(encoding="utf-8")).get(mid) or []
    except (OSError, ValueError):
        known = []
    if known[:-1] == key:
        return known[-1]
    try:
        out = mm.run(machine, f"docker inspect --type container --format '{{{{.Id}}}}' {own} 2>/dev/null || true", docker=True, mux=True, timeout=20)
    except (RuntimeError, OSError, subprocess.SubprocessError):  # serveren svarer ikke, men dens maskiner ligger her
        return any(meta(n).get("mid") == mid for n in names())
    found = out.decode("utf-8", "replace").strip() == own
    with mm.edit_json(file, {}) as data:
        data[mid] = [*key, found]
    return found


# --- Mapperne ---

def folder(name: str) -> Path:
    leaf = name.removeprefix(PREFIX)
    if not name.startswith(PREFIX) or not _LEAF_RE.match(leaf):
        raise ValueError("Ukendt testmaskine")
    path = VMS / leaf
    if path.is_symlink():
        raise ValueError("Testmaskinens mappe er en genvej, så den bruges ikke")
    return path


def names() -> list[str]:
    try:
        return sorted(PREFIX + p.name for p in VMS.iterdir() if _LEAF_RE.match(p.name) and (p / META).is_file())
    except OSError:
        return []


def has(name: str) -> bool:
    return (folder(name) / META).is_file()


def moving(name: str) -> bool:
    return (folder(name) / MOVING).is_file()


def meta(name: str) -> dict[str, Any]:
    for file in (META, MOVING):
        try:
            return json.loads((folder(name) / file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


def write_meta(name: str, facts: dict[str, Any], file: str = META) -> None:
    """Koden til maskinen står i den, så kun hubben må læse den."""
    path = folder(name) / file
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")  # to kan skrive samtidig
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(json.dumps(facts, indent=2, ensure_ascii=False))
    tmp.replace(path)


def installed(name: str) -> bool:
    return bool(meta(name).get("installed"))


def mark_installed(name: str) -> None:
    """Står i maskinens egen mappe, så det stadig vides, når serveren har været fjernet fra listen."""
    if has(name) and not installed(name):
        write_meta(name, {**meta(name), "installed": True})


# --- Er den tændt ---

def _run_dir(name: str) -> Path:
    folder(name)  # kun rigtige navne
    return RUN / name


def _born(pid: int) -> str:
    """Hvornår processen startede. Et nummer kan blive brugt igen, men ikke sammen med samme tid."""
    return Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()[19]


def _info(name: str) -> dict[str, Any]:
    try:
        return json.loads((_run_dir(name) / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_info(name: str, info: dict[str, Any]) -> None:
    tmp = _run_dir(name) / "run.tmp"
    tmp.write_text(json.dumps(info), encoding="utf-8")
    tmp.replace(tmp.with_name("run.json"))


def _alive(name: str, info: dict[str, Any]) -> bool:
    try:
        line = Path(f"/proc/{int(info['pid'])}/cmdline").read_bytes().decode("utf-8", "replace")
        return f"process={name}\0" in line and _born(info["pid"]) == info["started"]
    except (OSError, KeyError, ValueError, IndexError):
        return False


def running(name: str) -> bool:
    return _alive(name, _info(name))


def on() -> list[str]:
    """Alle, der er tændt, også en, der er ved at flytte ind."""
    try:
        return sorted(p.name for p in RUN.iterdir() if p.name.startswith(PREFIX) and running(p.name))
    except OSError:
        return []


def _problem(name: str) -> str:
    """Det sidste, QEMU sagde. Advarsler er ikke grunden til, at den gik i stå."""
    try:
        lines = (_run_dir(name) / "err.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    lines = [x.strip() for x in lines if x.strip() and "warning:" not in x and "terminating on signal" not in x]
    return lines[-1].removeprefix("qemu-system-x86_64: ")[:300] if lines else ""


def state(name: str) -> dict[str, Any]:
    """Samme form som de maskiner, der kører i deres egen container."""
    info = _info(name)
    up = _alive(name, info)
    error = "" if up or info.get("clean") else _problem(name)
    return {**meta(name), "name": name, "inside": True, "storage": str(folder(name)), "state": "running" if up else "exited", "ready": False, "restart": "no",
            "error": error, "exit_code": 1 if error else 0, "started_at": f"{info['started']}.{info['pid']}" if info else ""}


def port(name: str) -> int:
    """Porten på LOCAL, der fører ind til maskinens ssh. 0, når den er slukket."""
    info = _info(name)
    return int(info.get("port") or 0) if _alive(name, info) else 0


# --- Hvor meget de må bruge ---

def cores() -> int:
    """Så mange kerner må de tændte testmaskiner bruge tilsammen."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        return max(1, int(quota) // int(period) - SPARE_CORES)
    except (OSError, ValueError, ZeroDivisionError):  # ingen grænse på containeren
        return max(1, (os.cpu_count() or 1) - 2)


def _promised() -> float:
    """GB, som de tændte maskiner har fået lov til, men ikke har taget endnu. QEMU tager først hukommelsen, når maskinen bruger den."""
    left = 0.0
    for name in on():
        try:
            rss = re.search(r"^VmRSS:\s+(\d+)", Path(f"/proc/{_info(name)['pid']}/status").read_text(), re.M)
        except (OSError, KeyError):  # den slukkede lige nu
            continue
        left += max(0.0, float(meta(name).get("ram") or 0) - (int(rss[1]) / 1048576 if rss else 0))
    return left


def ram() -> tuple[float, float]:
    """Hele og ledig hukommelse i GB, som hubben ser den. Det, der er lovet til tændte testmaskiner, er ikke ledigt."""
    total, free = ram_guard.server()
    if (limit := ram_guard.chosen()) and (used := ram_guard.in_use()) is not None:
        total, free = min(total, limit), min(free, limit - used)
    return round(total, 1), round(max(0, free - _promised()), 1)


def most() -> float:
    """GB, som en ny testmaskine højst må få. Resten skal række til, at hubben kan arbejde videre som normalt, mens den er tændt."""
    (total, free), promised = ram_guard.server(), _promised()
    ways = [ram()[1] - SPARE_RAM, free - promised - ram_guard.FREE_LEAVE[1] * ram_guard.reserve(total)]
    if (limit := ram_guard.chosen()) and (used := ram_guard.in_use()) is not None:
        ways.append(limit * ram_guard.LEAVE[1] / 100 - used - promised)
    return max(0.0, min(ways))


def host_info() -> dict[str, Any]:
    VMS.mkdir(parents=True, exist_ok=True)
    disk, (total, free) = shutil.disk_usage(VMS), ram()
    return {"kvm": True, "inside": True, "cpu": cores(), "ram_total": total, "ram_free": free,
            "spare": math.ceil(max(SPARE_RAM, free - most())) + 1,  # 1 GB mere end check_room, for der kan blive brugt lidt mere, mens Windows hentes
            "could_be_inside": False,
            "disks": [{"path": str(VMS), "fs": "", "free_gb": int(disk.free / 1e9), "size_gb": int(disk.total / 1e9), "suggest": str(VMS)}]}


# --- Tænd og sluk ---

def qmp(name: str, commands: list[dict[str, Any]], timeout: float = 20) -> list[dict[str, Any]]:
    """Kun én kan tale med maskinen ad gangen. De andre venter i kø, så forbindelsen er altid kort."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(str(_run_dir(name) / "qmp"))
        with s.makefile("rw", encoding="utf-8") as f:
            def call(command: dict[str, Any]) -> dict[str, Any]:
                f.write(json.dumps(command) + "\n")
                f.flush()
                while line := f.readline():
                    answer = json.loads(line)
                    if "return" in answer or "error" in answer:
                        return answer
                raise RuntimeError("Testmaskinen blev slukket imens")
            f.readline()
            call({"execute": "qmp_capabilities"})
            return [call(c) for c in commands]


def _firmware(path: Path, ending: str) -> Path:
    found = sorted(path.glob(f"*{ending}"))
    if not found:
        raise RuntimeError("Der mangler en fil i testmaskinens mappe, så den kan ikke starte")
    return found[0]


def arguments(name: str, facts: dict[str, Any]) -> list[str]:
    """Hele kommandoen. `hw` må ikke ændres på en færdig maskine, for så passer dens drivere ikke, og den starter ikke:
    "dockur" er lavet af billedet dockurr/windows, "ny" er Windows lavet her, og "sky" er Linux."""
    path, run, hw = folder(name), _run_dir(name), facts["hw"]
    cpu = min(int(facts["cpu"]), cores())
    disk = path / {"dockur": "data.img", "ny": "disk.img", "sky": "cloud.qcow2"}[hw]
    try:
        os.close(os.open(disk, os.O_RDWR | os.O_DIRECT))
        speed = "cache=none,aio=native"
    except OSError:  # nogle filsystemer kan ikke
        speed = "cache=writeback,aio=threads"
    hyperv = "hv_passthrough,-hv-apicv,-hv-evmcs"
    args = ["nice", "-n", "5", "qemu-system-x86_64", "-nodefaults", "-name", f"{name},process={name}",
            "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
            "-m", f"{int(facts['ram'])}G", "-smp", f"{cpu},sockets=1,dies=1,cores={cpu},threads=1",
            "-machine", "type=q35,accel=kvm,smm=off,graphics=off,vmport=off,dump-guest-core=off,hpet=off",
            "-display", f"vnc=unix:{run}/vnc", "-device", "virtio-vga", "-qmp", f"unix:{run}/qmp,server=on,wait=off",
            "-serial", f"file:{run}/serial.log", "-D", f"{run}/qemu.log",
            "-device", "qemu-xhci,id=xhci,p2=7,p3=7", "-device", "usb-tablet",
            # Porten vælger systemet selv, og den kan kun nås inde i hubben.
            "-netdev", f"user,id=hostnet0,hostfwd=tcp:{LOCAL}:0-:22",
            "-device", f"{'e1000e' if hw == 'ny' else 'virtio-net-pci'},id=net0,netdev=hostnet0,romfile=,mac={facts['mac']}",
            "-object", "rng-random,id=objrng0,filename=/dev/urandom", "-device", "virtio-rng-pci,rng=objrng0,id=rng0,bus=pcie.0",
            "-drive", f"file={_firmware(path, '.rom')},if=pflash,unit=0,format=raw,readonly=on",
            "-drive", f"file={_firmware(path, '.vars')},if=pflash,unit=1,format=raw"]
    if hw == "ny":
        args += ["-cpu", f"host,migratable=no,+invtsc,{hyperv}", "-rtc", "base=localtime",
                 "-drive", f"file={disk},id=d0,format=raw,{speed},discard=unmap,detect-zeroes=unmap,if=none", "-device", "nvme,drive=d0,serial=aihub,bootindex=1"]
        for i, (iso, boot) in enumerate((("install.iso", ",bootindex=2"), ("svar.iso", ""))):
            if (path / iso).is_file():  # de slettes, når Windows er installeret
                args += ["-drive", f"file={path / iso},id=c{i},format=raw,readonly=on,if=none,media=cdrom", "-device", f"ide-cd,drive=c{i},bus=ide.{i}{boot}"]
        return args
    if hw == "dockur":
        args += ["-cpu", f"host,kvm=on,l3-cache=on,+hypervisor,migratable=no,+invtsc,{hyperv}", "-global", "kvm-pit.lost_tick_policy=discard",
                 "-rtc", "base=localtime", "-global", "ICH9-LPC.disable_s3=1", "-global", "ICH9-LPC.disable_s4=1"]
    else:
        args += ["-cpu", "host,migratable=no", "-drive", f"file={path}/seed.iso,format=raw,if=virtio,readonly=on"]
    return [*args, "-object", "iothread,id=io2",
            "-drive", f"file={disk},id=data3,format={'raw' if hw == 'dockur' else 'qcow2'},{speed},discard=unmap,detect-zeroes=on,if=none",
            "-device", "virtio-scsi-pci,id=data3bus,bus=pcie.0,addr=0xa,iothread=io2,hotplug=off",
            "-device", "scsi-hd,drive=data3,bus=data3bus.0,channel=0,scsi-id=0,lun=0,rotation_rate=1,bootindex=3"]


@contextmanager
def _one_at_a_time():
    """To, der starter samtidig, skal ikke begge regne med den samme ledige plads."""
    RUN.mkdir(parents=True, exist_ok=True)
    with open(RUN / ".start.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def _one_machine(name: str):
    """Tænd, sluk og slet af samme maskine sker efter tur. Andre maskiner venter ikke."""
    RUN.mkdir(parents=True, exist_ok=True)
    with open(RUN / f".{name}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def closing() -> bool:
    """Hubben er ved at lukke. Mærket gælder kun kort, så en afbrudt opdatering ikke spærrer for altid."""
    try:
        return time.time() - CLOSING.stat().st_mtime < 600
    except OSError:
        return False


def check_room(facts: dict[str, Any]) -> None:
    used = sum(int(meta(n).get("cpu") or 0) for n in on())
    if used and used + int(facts["cpu"]) > cores():
        raise RuntimeError("Der er ikke kerner nok til flere testmaskiner på én gang. Sluk en af de andre først.")
    if ram_guard.level() >= 2:
        raise RuntimeError("Hukommelsen er næsten brugt op, så testmaskinen kan ikke tændes lige nu. Vent lidt, eller sluk noget andet først.")
    if int(facts["ram"]) > (room := most()):
        raise RuntimeError(f"Der er ikke nok ledig hukommelse lige nu. Testmaskinen skal bruge {facts['ram']} GB, og der er kun plads til {int(room)} GB. Resten skal være til hubben og serveren.")


def start(name: str) -> None:
    with _one_at_a_time(), _one_machine(name):
        if running(name):
            return
        if closing():
            raise RuntimeError("Hubben er ved at genstarte. Prøv igen om lidt.")
        if not KVM.exists():
            raise RuntimeError("Hubben har ikke længere adgang til /dev/kvm, så testmaskinen kan ikke starte")
        if not GUARD.is_file():
            raise RuntimeError("Den del, der holder testmaskinen ude af hubben, mangler. Derfor startes den ikke.")
        if not os.access(KVM, os.R_OK | os.W_OK):  # det er kun containerens egen fil, ikke serverens
            subprocess.run(["sudo", "-n", "chown", str(os.getuid()), str(KVM)], stdin=subprocess.DEVNULL, capture_output=True)
        facts = meta(name)
        if not facts:
            raise ValueError("Testmaskinen findes ikke")
        check_room(facts)
        if installed(name):
            _drop_isos(name)
        run = _run_dir(name)
        shutil.rmtree(run, ignore_errors=True)
        run.mkdir(mode=0o700)
        # Egen session: den kører videre, når kommandoen, der tændte den, er færdig, og når hubben skifter udgave.
        with open(run / "err.log", "w") as err:
            proc = subprocess.Popen(arguments(name, facts), stdin=subprocess.DEVNULL, stdout=err, stderr=err, start_new_session=True, cwd="/",
                                    env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8", "LD_PRELOAD": str(GUARD),
                                         **({"TZ": os.environ["TZ"]} if os.environ.get("TZ") else {})})
        try:
            started = _born(proc.pid)
        except (FileNotFoundError, OSError, IndexError):
            started = ""
        if proc.poll() is not None or not started:
            proc.wait()
            raise RuntimeError(_problem(name) or "Testmaskinen gik i stå, da den blev tændt")
        info = {"pid": proc.pid, "started": started}
        # Nogen skal tage imod den, når den slukkes. Ellers bliver den stående som en død proces i hubben.
        threading.Thread(target=proc.wait, daemon=True).start()
        _write_info(name, info)
        try:  # mangler serveren hukommelse, er det testmaskinen, der må gå, og ikke hubben
            Path(f"/proc/{proc.pid}/oom_score_adj").write_text("800")
        except OSError:
            pass
        limit = time.monotonic() + 20
        while "port" not in info:
            if proc.poll() is not None:
                raise RuntimeError(_problem(name) or "Testmaskinen gik i stå, da den blev tændt")
            try:
                net = qmp(name, [{"execute": "human-monitor-command", "arguments": {"command-line": "info usernet"}}])[0].get("return", "")
                if found := re.search(r"HOST_FORWARD\]?\s+\S+\s+" + re.escape(LOCAL) + r"\s+(\d+)", net):
                    info["port"] = int(found[1])
            except (OSError, ValueError, RuntimeError):
                pass
            if "port" not in info:
                if time.monotonic() > limit:
                    proc.kill()
                    raise RuntimeError("Testmaskinen svarede ikke, da den blev tændt")
                time.sleep(0.2)
        _write_info(name, info)
    if facts.get("iso") and not installed(name):  # en almindelig Windows-fil starter først, når der trykkes på en tast
        for _ in range(12):
            _tell(name, {"execute": "send-key", "arguments": {"keys": [{"type": "qcode", "data": "ret"}]}})
            time.sleep(1)


def _tell(name: str, command: dict[str, Any]) -> None:
    try:
        qmp(name, [command], timeout=5)
    except (OSError, ValueError, RuntimeError):
        pass  # den er ved at slukke, eller den svarer ikke. Så prøves det hårdere.


def _gone(name: str, info: dict[str, Any], seconds: float) -> bool:
    limit = time.monotonic() + seconds
    while _alive(name, info):
        if time.monotonic() > limit:
            return False
        time.sleep(0.2)
    return True


def _stop_unlocked(name: str) -> None:
    info = _info(name)
    if _alive(name, info):
        for wait in (20, 70):
            _tell(name, {"execute": "system_powerdown"})
            if _gone(name, info, wait):
                break
        else:
            _tell(name, {"execute": "quit"})
            if not _gone(name, info, 5):
                os.kill(info["pid"], signal.SIGKILL)
                _gone(name, info, 5)
        _write_info(name, {**info, "clean": True})
    if installed(name):
        _drop_isos(name)


def stop(name: str) -> None:
    """Slukker pænt, som med et tryk på tænd-knappen. Svarer systemet ikke, slukkes der alligevel til sidst."""
    with _one_machine(name):
        _stop_unlocked(name)


def stop_all() -> None:
    """Før containeren skiftes ud. Fra nu af kan ingen tændes, heller ikke af en agent."""
    RUN.mkdir(parents=True, exist_ok=True)
    CLOSING.write_text("")
    with _one_at_a_time():  # en, der lige var ved at starte, skal med
        up = on()
    if up:
        with ThreadPoolExecutor(max_workers=len(up)) as pool:
            list(pool.map(stop, up))


def open_again() -> None:
    CLOSING.unlink(missing_ok=True)


# --- Skærm og fjernelse ---

def screenshot(name: str) -> bytes:
    file = _run_dir(name) / f"skaerm-{secrets.token_hex(4)}.png"
    try:
        answer = qmp(name, [{"execute": "screendump", "arguments": {"filename": str(file), "format": "png"}}])[0]
        if "error" in answer:
            raise RuntimeError(answer["error"].get("desc", "Skærmen kunne ikke hentes"))
        return file.read_bytes()
    finally:
        file.unlink(missing_ok=True)


def screen_command(name: str) -> list[str]:
    return ["socat", "-", f"UNIX-CONNECT:{_run_dir(name)}/vnc"]


def delete(name: str) -> None:
    with _one_machine(name):
        _stop_unlocked(name)
        path = folder(name)
        if path.exists():
            shutil.rmtree(path)
        shutil.rmtree(_run_dir(name), ignore_errors=True)


def _copy(files: list[Path], target: Path) -> None:
    for file in files:
        _tool(["cp", "--reflink=auto", "--sparse=always", "-p", str(file), str(target)], "Kopien kunne ikke laves", 1800)
    os.sync()


def save(name: str) -> None:
    """Samme mappe som for maskiner i egen container, så en, der blev gemt før den flyttede ind, stadig kan bruges."""
    path = folder(name)
    new, old = path / ".ren-ny", path / ".ren"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir()
    try:
        # Kopien laves færdig, før den gamle fjernes. Fejler den, f.eks. fordi disken er fuld, bliver den gamle liggende.
        _copy([f for f in path.iterdir() if f.is_file() and f.suffix != ".iso" and not f.name.startswith((META, MOVING))], new)
        shutil.rmtree(old, ignore_errors=True)
        new.rename(old)
    finally:
        shutil.rmtree(new, ignore_errors=True)


def reset(name: str) -> None:
    path = folder(name)
    saved, new = path / ".ren", path / ".tilbage"
    if not saved.is_dir():
        raise ValueError("Gem først en ren tilstand")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir()
    try:  # først en hel kopi ved siden af. Går det galt, er maskinens egen disk ikke rørt.
        _copy([f for f in saved.iterdir() if f.is_file()], new)
        for file in list(new.iterdir()):
            file.replace(path / file.name)
    finally:
        shutil.rmtree(new, ignore_errors=True)


# --- Flyt ind ---

def why_not_move(vm: dict[str, Any], installed: bool) -> str:
    """Tom, når en maskine i egen container på samme server kan flytte ind."""
    leaf, parent = vm["name"].removeprefix(PREFIX), str(vm.get("storage") or "").rpartition("/")
    if not usable():
        return "Den kan flytte ind i hubben, når hubben får adgang til /dev/kvm."
    if not VMS_HOST or parent[0] != VMS_HOST or parent[2] != leaf:
        return f"Den kan ikke flytte ind i hubben, for dens disk ligger i {parent[0]}, og den mappe kan hubben ikke se."
    if not installed:
        return "Den kan flytte ind i hubben, når den er installeret færdig."
    return ""


def take_over(name: str, vm: dict[str, Any], mid: str) -> None:
    """Gør mappen klar til at starte herinde. Indtil `settle` kan det gøres om med `give_back`."""
    path, windows = folder(name), vm["family"] == "windows"
    if not (path / ("data.img" if windows else "cloud.qcow2")).is_file():
        raise RuntimeError("Testmaskinens disk blev ikke fundet")
    # Filerne er lavet af root. Den gamle container kører også som root, så den kan stadig bruge dem bagefter.
    own = f"{os.getuid()}:{os.getgid()}"
    _tool(["sudo", "-n", "chown", "-hR", own, str(path)], "Hubben kunne ikke få adgang til testmaskinens filer")
    macs = [f.read_text(errors="replace").strip() for f in path.glob("*.mac")]
    if not macs or not re.fullmatch(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", macs[0]):
        raise RuntimeError("Testmaskinens netværksadresse blev ikke fundet")
    firmware = _firmware(path, ".vars")
    _firmware(path, ".rom")
    before = firmware.with_name(firmware.name + ".foer")
    if not before.exists():
        shutil.copy2(firmware, before)
    keep = {k: v for k, v in vm.items() if k not in ("name", "host", "state", "ready", "error", "exit_code", "started_at", "restart", "on", "inside")}
    write_meta(name, {**keep, "storage": str(path), "installed": True, "hw": "dockur" if windows else "sky", "mac": macs[0], "mid": mid}, MOVING)


def settle(name: str) -> None:
    path = folder(name)
    (path / MOVING).replace(path / META)
    for file in path.glob("*.vars.foer"):
        file.unlink()


def give_back(name: str) -> None:
    stop(name)
    path = folder(name)
    for file in path.glob("*.vars.foer"):
        file.replace(file.with_suffix(""))
    (path / MOVING).unlink(missing_ok=True)


# --- Nye maskiner ---

def _tool(args: list[str], problem: str, timeout: int = 120, **how: Any) -> bytes:
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=how.pop("stdout", subprocess.PIPE), stderr=subprocess.PIPE, timeout=timeout, **how)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{problem}. Det tog for lang tid.")
    if proc.returncode:
        why = proc.stderr.decode("utf-8", "replace").strip()[-200:]
        raise RuntimeError(f"{problem}{': ' + why if why else ''}")
    return proc.stdout or b""


def _prepare(name: str) -> Path:
    """En tom mappe. En rest fra en afbrudt oprettelse laves forfra."""
    path = folder(name)
    if has(name) or moving(name) or running(name):
        raise RuntimeError("Testmaskinen findes allerede")
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, mode=0o700)
    # Maskinen har sin egen kopi, så en ny udgave af filerne i hubben aldrig ændrer en færdig maskine.
    shutil.copyfile(OVMF / "OVMF_CODE_4M.fd", path / "uefi.rom")
    shutil.copyfile(OVMF / "OVMF_VARS_4M.fd", path / "uefi.vars")
    return path


def _iso(files: dict[str, str], target: Path, label: str) -> None:
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        for name, text in files.items():
            file = Path(tmp) / name
            file.parent.mkdir(exist_ok=True)
            file.write_text(text, encoding="utf-8", newline="")
        _tool(["genisoimage", "-quiet", "-output", str(target), "-volid", label, "-joliet", "-rock", tmp], "Opsætningen kunne ikke laves")
    target.chmod(0o600)


def _finish(name: str, cfg: dict[str, Any], hw: str, mid: str) -> None:
    facts = {k: v for k, v in cfg.items() if k not in ("name", "inside")}
    write_meta(name, {**facts, "hw": hw, "mac": "02:" + ":".join(f"{b:02x}" for b in secrets.token_bytes(5)), "mid": mid})


def make_linux(cfg: dict[str, Any], mid: str, url: str, seed: dict[str, str], say: Callable[[str], None]) -> None:
    path = _prepare(cfg["name"])
    say("Henter " + cfg["system_name"])
    _iso(seed, path / "seed.iso", "cidata")
    disk = path / "cloud.qcow2"
    _tool(["wget", "-nv", "--tries=5", "--timeout=30", "-O", str(disk), url], f"{cfg['system_name']} kunne ikke hentes. Har serveren adgang til internettet?", 3600)
    _tool(["qemu-img", "resize", "-q", "-f", "qcow2", str(disk), f"{cfg['disk']}G"], "Disken kunne ikke laves")  # systemet fylder selv disken ud første gang
    _finish(cfg["name"], cfg, "sky", mid)


def make_windows(cfg: dict[str, Any], mid: str, answer: dict[str, str], culture: str, say: Callable[[str], None]) -> None:
    path = _prepare(cfg["name"])
    say("Henter " + cfg["system_name"])
    if cfg["iso"]:
        _fetch_iso(mid, cfg["iso"], path / "install.iso")
    else:
        _build_iso(cfg, culture, path, say)
    say("Gør klar")
    _iso(answer, path / "svar.iso", "AIHUB")
    with open(path / "disk.img", "wb") as disk:
        disk.truncate(int(cfg["disk"]) * 2 ** 30)  # fylder kun det, der bliver brugt
    _finish(cfg["name"], cfg, "ny", mid)


def _fetch_iso(mid: str, source: str, target: Path) -> None:
    """Filen ligger på serveren, og hubben kan ikke se serverens mapper. Den føres gennem den forbindelse, der er i forvejen."""
    machine = mm._get(mid)
    size = int(mm.run(machine, f"stat -Lc %s {shlex.quote(source)}", mux=True))
    if shutil.disk_usage(target.parent).free < size + 20 * 10 ** 9:
        raise RuntimeError("Der er ikke plads nok på hubbens disk")
    with open(target, "wb") as out:
        _tool(mm.argv(machine, f"cat {shlex.quote(source)}", mux=True), "Windows-filen kunne ikke hentes fra serveren", 3600, stdout=out)
    if target.stat().st_size != size:
        raise RuntimeError("Windows-filen blev ikke hentet helt. Prøv igen.")


_OWN_ISO = "Prøv igen om lidt, eller lav en ny med din egen Windows-fil."


def find_windows(catalog: bytes, culture: str) -> tuple[str, str]:
    """Adressen og kontrolsummen på Windows Pro i Microsofts liste."""
    for f in ET.fromstring(catalog).iter("File"):
        if ((f.findtext("Architecture") or "").lower(), (f.findtext("LanguageCode") or "").lower(), f.findtext("Edition")) == ("x64", culture.lower(), "Professional"):
            url, sha = f.findtext("FilePath") or "", (f.findtext("Sha1") or "").lower()
            if re.match(r"https?://[\w.-]+\.microsoft\.com/", url) and re.fullmatch(r"[0-9a-f]{40}", sha):
                return url, sha
    raise RuntimeError(f"Microsofts liste har ikke Windows på det valgte sprog. {_OWN_ISO}")


def _build_iso(cfg: dict[str, Any], culture: str, path: Path, say: Callable[[str], None]) -> None:
    """Microsofts egen pakke til installation, lavet om til en fil, maskinen kan starte fra."""
    failed = f"Windows kunne ikke hentes fra Microsoft. {_OWN_ISO}"
    if shutil.disk_usage(path).free < 35 * 10 ** 9:
        raise RuntimeError("Der er ikke plads nok på hubbens disk")
    work = path / ".hent"
    tree = work / "t"
    tree.mkdir(parents=True)
    try:
        _tool(["curl", "-sSfL", "--proto", "=https", "--proto-redir", "=https", "--retry", "3", "-m", "120", "-o", str(work / "liste.cab"), f"https://go.microsoft.com/fwlink/?LinkId={CATALOGS[cfg['system']]}"], failed)
        url, sha = find_windows(_tool(["cabextract", "-q", "-p", "-F", "products.xml", str(work / "liste.cab")], failed), culture)
        esd = work / "w.esd"
        _tool(["curl", "-sSfL", "--retry", "5", "-C", "-", "--speed-limit", "10000", "--speed-time", "60", "-o", str(esd), url], failed, 7200)
        say("Kontrollerer det hentede")
        if _tool(["sha1sum", str(esd)], failed, 600).split()[0].decode() != sha:  # filen hentes uden kryptering, men listen gør ikke
            raise RuntimeError(f"Den hentede Windows passer ikke med Microsofts liste, så den bruges ikke. {_OWN_ISO}")
        say(f"Pakker {cfg['system_name']} ud")
        problem = "Windows kunne ikke pakkes ud"
        wim = lambda *args: _tool(["nice", "-n", "5", "wimlib-imagex", *map(str, args)], problem, 3600)
        editions = re.search(rb"^Index:\s*(\d+)(?:(?!^Index:).)*?^Edition ID:\s*Professional\s*$", wim("info", esd), re.M | re.S)
        if not editions:
            raise RuntimeError(f"{problem}. {_OWN_ISO}")
        wim("apply", esd, 1, tree, "--quiet")
        wim("export", esd, 2, tree / "sources/boot.wim", "--compress=LZX", "--quiet")
        wim("export", esd, 3, tree / "sources/boot.wim", "--boot", "--quiet")
        wim("export", esd, int(editions[1]), tree / "sources/install.esd", "--compress=LZMS", "--solid", "--quiet")
        esd.unlink()
        _tool(["genisoimage", "-quiet", "-o", str(path / "install.iso"), "-b", "boot/etfsboot.com", "-no-emul-boot", "-c", "BOOT.CAT", "-iso-level", "4", "-J", "-l", "-D", "-N",
               "-joliet-long", "-relaxed-filenames", "-V", "AIHUBWIN", "-udf", "-allow-limited-size", "-eltorito-alt-boot", "-eltorito-boot", "efi/microsoft/boot/efisys_noprompt.bin",
               "-no-emul-boot", str(tree)], problem, 1800)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _drop_isos(name: str) -> None:
    """Windows er installeret, så filerne til det skal ikke fylde mere. Svarfilen har også maskinens kode i sig."""
    for iso in ("install.iso", "svar.iso"):
        (folder(name) / iso).unlink(missing_ok=True)


def answers(cfg: dict[str, Any], culture: str, setup: str, key: str) -> dict[str, str]:
    """Svarene til Windows' installation, så ingen skal trykke på noget. Samme opsætning som i egen container bagefter."""
    kind = 'processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"'
    user, code, server = escape(cfg["user"]), escape(cfg["password"]), cfg["system"] not in CATALOGS

    def part(name: str, body: str) -> str:
        return f'<component name="Microsoft-Windows-{name}" {kind}>{body}</component>'

    def steps(tag: str, item: str, path: str, lines: list[str]) -> str:
        return f"<{tag}>" + "".join(f'<{item} wcm:action="add"><Order>{i}</Order><{path}>{escape(line)}</{path}></{item}>' for i, line in enumerate(lines, 1)) + f"</{tag}>"

    def make(order: int, kind_: str, size: str) -> str:
        return f'<CreatePartition wcm:action="add"><Order>{order}</Order><Type>{kind_}</Type>{size}</CreatePartition>'

    def format_(order: int, number: int, rest: str) -> str:
        return f'<ModifyPartition wcm:action="add"><Order>{order}</Order><PartitionID>{number}</PartitionID>{rest}</ModifyPartition>'

    places = f"<InputLocale>{culture}</InputLocale><SystemLocale>{culture}</SystemLocale><UILanguage>{culture}</UILanguage><UserLocale>{culture}</UserLocale>"
    disk = ('<DiskConfiguration><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk><CreatePartitions>' + make(1, "EFI", "<Size>300</Size>")
            + make(2, "MSR", "<Size>16</Size>") + make(3, "Primary", "<Extend>true</Extend>") + "</CreatePartitions><ModifyPartitions>" + format_(1, 1, "<Format>FAT32</Format>")
            + format_(2, 3, "<Format>NTFS</Format><Letter>C</Letter>") + "</ModifyPartitions></Disk></DiskConfiguration>")
    # Microsofts offentlige nøgle vælger Pro. Den aktiverer ikke Windows. Server har ingen, så dér vælges udgaven med skrivebord.
    license_ = "" if server else "<ProductKey><Key>VK7JG-NPHTM-C97JM-9MPGT-3V66T</Key><WillShowUI>OnError</WillShowUI></ProductKey>"
    pick = '<InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/INDEX</Key><Value>2</Value></MetaData></InstallFrom>' if server else ""
    install = (f"<ImageInstall><OSImage>{pick}<InstallTo><DiskID>0</DiskID><PartitionID>3</PartitionID></InstallTo></OSImage></ImageInstall>"
               "<DynamicUpdate><Enable>false</Enable><WillShowUI>Never</WillShowUI></DynamicUpdate>" f"<UserData><AcceptEula>true</AcceptEula>{license_}</UserData>"
               + steps("RunSynchronous", "RunSynchronousCommand", "Path", [rf"reg add HKLM\SYSTEM\Setup\LabConfig /v Bypass{k}Check /t REG_DWORD /d 1 /f" for k in ("TPM", "SecureBoot", "RAM", "CPU")]))
    password = f"<Password><Value>{code}</Value><PlainText>true</PlainText></Password>"
    admin = f"<AdministratorPassword><Value>{code}</Value><PlainText>true</PlainText></AdministratorPassword>" if server else ""
    account = (f'<UserAccounts>{admin}<LocalAccounts><LocalAccount wcm:action="add"><Name>{user}</Name><Group>Administrators</Group>{password}</LocalAccount></LocalAccounts></UserAccounts>'
               f"<AutoLogon><Username>{user}</Username><Enabled>true</Enabled><LogonCount>65432</LogonCount>{password}</AutoLogon>"
               "<OOBE><HideEULAPage>true</HideEULAPage><HideLocalAccountScreen>true</HideLocalAccountScreen><HideOnlineAccountScreens>true</HideOnlineAccountScreens>"
               "<HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE><ProtectYourPC>3</ProtectYourPC></OOBE>")
    first = r"cmd /c for %d in (D E F G) do if exist %d:\oem\install.bat (xcopy /e /i /y %d:\oem C:\OEM & call C:\OEM\install.bat)"
    offline = r"reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\OOBE /v BypassNRO /t REG_DWORD /d 1 /f"
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">'
           '<settings pass="windowsPE">' + part("International-Core-WinPE", f"<SetupUILanguage><UILanguage>{culture}</UILanguage></SetupUILanguage>{places}") + part("Setup", disk + install)
           + '</settings><settings pass="offlineServicing">' + part("LUA-Settings", "<EnableLUA>false</EnableLUA>")
           + '</settings><settings pass="specialize">' + part("Shell-Setup", "<ComputerName>*</ComputerName>") + part("Deployment", steps("RunSynchronous", "RunSynchronousCommand", "Path", [offline]))
           + '</settings><settings pass="oobeSystem">' + part("International-Core", places) + part("SecureStartup-FilterDriver", "<PreventDeviceEncryption>true</PreventDeviceEncryption>")
           + part("Shell-Setup", account + steps("FirstLogonCommands", "SynchronousCommand", "CommandLine", [first])) + "</settings></unattend>")
    return {"autounattend.xml": xml, "oem/setup.ps1": setup.replace("\n", "\r\n"), "oem/key.pub": key + "\r\n",
            "oem/install.bat": "@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File C:\\OEM\\setup.ps1\r\n"}
