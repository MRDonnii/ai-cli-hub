"""Prøverum: et program eller en webside afprøves inde i hubbens egen container i stedet for i en ny.

Kommandoen `proeverum` starter en vogter pr. rum. Vogteren er agentens egen proces med agentens egne rettigheder.
Den ejer alt, der kører i rummet, og lukker og rydder op, når prøven er slut, agenten er væk, eller rummet står ubrugt.
Rummene lever derfor videre, når hubben skifter udgave, og intet her kræver, at hubben svarer.
Bruger kun Pythons eget bibliotek, så kommandoen er hurtig.
"""
from __future__ import annotations

import ctypes
import fcntl
import hashlib
import json
import os
import re
import resource
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from app import ram_guard

ROOT = Path(os.environ.get("AI_HUB_ROOMS_DIR", "/tmp/proeverum"))
STORE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "proeverum"  # browserne. Overlever en opdatering
MARK = "AI_HUB_PROEVERUM"  # rummets mappe. Står i miljøet hos alt, der kører i rummet, så det kan findes, også hvis vogteren er død
LIVE_DATA = Path("/data")  # den rigtige hubs data i containeren
ROOMS, BROWSERS = 6, 2  # så mange ad gangen, resten venter
CORES = 2
MEMORY, MEMORY_MAX, BROWSER_MEMORY = 1500, 6000, 2500  # MB
IDLE, LIFE, LIFE_MAX = 20, 120, 480  # minutter
FILE_MAX = 2 << 30
PROCESSES = 500
DISK_FREE = 3 << 30  # serverens disk må aldrig blive fyldt af en prøve
LOG_MAX = 20 << 20
QUEUE_S = 540
KEEP_ENDED = 3600
AGENTS = {"claude": "Claude", "codex": "ChatGPT", "agy": "Gemini", "gemini": "Gemini", "grok": "Grok"}
PLAYWRIGHT = "1.56.0"
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_libc = ctypes.CDLL(None, use_errno=True)


class RoomError(RuntimeError):
    """En fejl, agenten selv kan gøre noget ved."""


# --- Processer ---

def _stat(pid: int) -> list[str]:
    """Felterne efter programmets navn: [tilstand, forælder, …]. Tom, når processen er væk."""
    try:
        return Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()
    except (OSError, IndexError):
        return []


def _ident(pid: int) -> list[Any]:
    """Nummer og starttid. Et nummer alene kan være genbrugt af et andet program."""
    got = _stat(pid)
    return [pid, got[19] if got else ""]


def _lives(ident: Any) -> bool:
    if not ident:
        return False
    got = _stat(ident[0])
    return bool(got) and got[0] != "Z" and got[19] == ident[1]


def _pids() -> list[int]:
    return [int(p) for p in os.listdir("/proc") if p.isdigit()]


def _below(top: int) -> list[int]:
    """Alle processer under `top`."""
    kids: dict[int, list[int]] = {}
    for pid in _pids():
        got = _stat(pid)
        if got and got[0] != "Z":
            kids.setdefault(int(got[1]), []).append(pid)
    found, todo = [], [top]
    while todo:
        new = kids.get(todo.pop(), [])
        found += new
        todo += new
    return found


def _marks() -> dict[int, str]:
    """Mappen for hver proces, der hører til et af vores rum. En hub, der selv prøves i et rum, har sine egne."""
    start, found = f"{MARK}={ROOT}/".encode(), {}
    for pid in _pids():
        try:
            for part in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
                if part.startswith(start) and pid != os.getpid():
                    found[pid] = os.fsdecode(part[len(MARK) + 1:])
        except OSError:
            continue
    return found


def _marked(folder: Path) -> list[int]:
    return [pid for pid, at in _marks().items() if at == str(folder)]


def _signal(pids: list[int], sig: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def _end(find: Any, grace: float = 4) -> None:
    """Beder pænt først. Det, der ikke lukker selv, bliver slået ned, også det, der når at starte imens."""
    _signal(find(), signal.SIGTERM)
    stop = time.monotonic() + grace
    while find() and time.monotonic() < stop:
        _reap()
        time.sleep(0.1)
    stop = time.monotonic() + 10
    while (left := find()) and time.monotonic() < stop:
        _signal(left, signal.SIGKILL)
        _reap()
        time.sleep(0.05)
    _reap()


def _reap(main: int = 0) -> None:
    """Rydder døde børn væk, som vi har arvet. Hovedprogrammets egen slutkode røres ikke."""
    for pid in _pids():
        got = _stat(pid)
        if got and got[0] == "Z" and int(got[1]) == os.getpid() and pid != main:
            try:
                os.waitpid(pid, os.WNOHANG)
            except OSError:
                pass


def _memory(pids: list[int]) -> int:
    """MB, hvor det, flere processer deler, kun tæller én gang."""
    total = 0
    for pid in pids:
        try:
            total += int(re.search(r"^Pss:\s+(\d+)", Path(f"/proc/{pid}/smaps_rollup").read_text(), re.M).group(1))
        except (OSError, AttributeError):
            continue
    return total >> 10


def _too_much(pids: list[int], memory: int) -> str:
    """Hvorfor en prøve skal stoppes nu. Tom, når alt er, som det skal være."""
    if len(pids) > PROCESSES:
        return f"det startede mere end {PROCESSES} processer"
    if shutil.disk_usage(ROOT).free < DISK_FREE:
        return "der næsten ikke er mere plads på serverens disk"
    if _memory(pids) > memory:
        return f"det brugte mere end {memory} MB hukommelse"
    return ""


def _adopt() -> None:
    """Det, der løsriver sig fra sin forælder, havner hos os og ikke hos containerens første proces."""
    _libc.prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER


def _spawn(cmd: list[str], place: int, **more: Any) -> subprocess.Popen:
    """Starter et program med de grænser, alt i et prøverum har. Intet her kræver særlige rettigheder."""
    cores = sorted(os.sched_getaffinity(0))
    mine = {cores[(place * CORES + i) % len(cores)] for i in range(CORES)}
    parent = os.getpid()

    def limits() -> None:
        _libc.prctl(1, signal.SIGKILL, 0, 0, 0)  # PR_SET_PDEATHSIG: dør vogteren, dør programmet
        if os.getppid() != parent:
            os._exit(1)
        os.nice(10)
        os.sched_setaffinity(0, mine)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        top = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_MAX, FILE_MAX) if top == resource.RLIM_INFINITY else (min(FILE_MAX, top), top))
        try:  # mangler serveren hukommelse, skal en prøve lukkes før alt andet
            with open("/proc/self/oom_score_adj", "w") as f:
                f.write("800")
        except OSError:
            pass

    return subprocess.Popen(cmd, start_new_session=True, preexec_fn=limits, **more)


def _agent() -> tuple[list[Any], str]:
    """Den agent, der har skrevet kommandoen. Rummet lukker, når den er færdig."""
    pid = os.getppid()
    while pid > 1:
        got = _stat(pid)
        if not got:
            break
        try:
            words = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:2]
        except OSError:
            words = []
        for word in words:
            name = os.path.basename(word.decode("utf-8", "replace"))
            if name in AGENTS:
                return _ident(pid), AGENTS[name]
        pid = int(got[1])
    return [], ""


# --- Rummene ---

def _root() -> Path:
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_uid != os.getuid():
        raise RoomError(f"Mappen {ROOT} tilhører en anden")
    for sub in (".plads", ".slut", ".browser"):
        (ROOT / sub).mkdir(mode=0o700, exist_ok=True)
    return ROOT


def _room(name: str) -> Path:
    if not _NAME.fullmatch(name):
        raise RoomError("Navnet må kun have små bogstaver a-z, tal og bindestreg")
    return ROOT / name


def _write(path: Path, data: Any) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _read(name: str) -> dict[str, Any]:
    try:
        room = json.loads((_room(name) / "rum.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return room if isinstance(room, dict) else {}


def _need(name: str) -> dict[str, Any]:
    room = _read(name)
    if not _lives(room.get("keeper")):
        raise RoomError(_farewell(name) or f"Der er ikke noget rum, der hedder {name}. Se dem med: proeverum list")
    return room


def _farewell(name: str) -> str:
    try:
        return (ROOT / ".slut" / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def _wipe(folder: Path) -> None:
    def open_up(fn: Any, path: str, _exc: Any) -> None:
        # Nogle værktøjer gemmer deres filer skrivebeskyttet
        for p in (os.path.dirname(path), path):
            if not os.path.islink(p) and os.path.exists(p):
                os.chmod(p, stat.S_IRWXU)
        fn(path)

    for _ in range(3):
        try:
            shutil.rmtree(folder, onexc=open_up)
            return
        except FileNotFoundError:
            if not folder.exists():
                return
        except OSError:
            time.sleep(0.2)
    shutil.rmtree(folder, ignore_errors=True)


def _hold_folder(folder: Path, wait: bool = False) -> int:
    """Låser mappen, mens et rum bliver lavet eller ryddet væk, så ingen anden rører den imens."""
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BaseException:
        os.close(fd)
        raise
    return fd


def _sweep_room(folder: Path) -> None:
    try:
        fd = _hold_folder(folder)
    except OSError:  # er ved at blive lavet eller er allerede væk
        return
    try:
        room = _read(folder.name)
        if _lives(room.get("keeper")) or (not room and time.time() - folder.stat().st_mtime < 30):
            return
        _end(lambda: _marked(folder), 1)
        _wipe(folder)
    finally:
        os.close(fd)


def _sweep_browser(folder: Path) -> None:
    pid, _, since = folder.name.partition("-")
    if not _lives([int(pid), since]):
        _end(lambda: _marked(folder), 1)
        _wipe(folder)


def _sweep_ended(file: Path) -> None:
    if time.time() - file.stat().st_mtime > KEEP_ENDED:
        file.unlink()


def sweep() -> None:
    """Rum, hvis vogter er død, f.eks. fordi containeren er genstartet. De andre passer sig selv."""
    if not ROOT.is_dir():
        return
    # Kun det, vi selv har lavet. En mappe med et andet navn er en andens
    todo = [(_sweep_room, f) for f in ROOT.iterdir() if _NAME.fullmatch(f.name)]
    todo += [(_sweep_browser, f) for f in (ROOT / ".browser").glob("*-*")] + [(_sweep_ended, f) for f in (ROOT / ".slut").glob("*")]
    for clean, path in todo:
        try:
            clean(path)
        except Exception:  # én mappe, der driller, må ikke holde på resten
            continue
    lost = [_ident(pid) for pid, at in _marks().items() if not os.path.exists(at)]  # mappen er slettet uden om os
    if lost:
        _end(lambda: [i[0] for i in lost if _lives(i)], 1)


def list_rooms() -> list[dict[str, Any]]:
    found = []
    for file in ROOT.glob("*/rum.json"):
        room = _read(file.parent.name) if _NAME.fullmatch(file.parent.name) else {}
        if _lives(room.get("keeper")):
            found.append(room)
    return sorted(found, key=lambda r: r["since"])


def stop(name: str, why: str = "") -> bool:
    """Lukker rummet og venter, til det er væk. `why` er det, agenten får at vide."""
    room = _read(name)
    if not _lives(room.get("keeper")):
        sweep()
        if (ROOT / name).exists():
            raise RoomError("Rummet er ved at starte. Prøv igen om lidt.")
        return False
    if why:
        try:
            (_room(name) / "hvorfor").write_text(why, encoding="utf-8")
        except OSError:
            pass
    _signal([room["keeper"][0]], signal.SIGTERM)
    for _ in range(150):
        if not _lives(room["keeper"]):
            return True
        time.sleep(0.1)
    raise RoomError("Rummet lukkede ikke. Prøv igen.")


def _exec_alive(file: Path) -> bool:
    """Om en `koer-*`-fil stadig hører til en levende proces (med PID-genbrugsbeskyttelse)."""
    rest = file.name.removeprefix("koer-")
    pid_str, _, born = rest.partition("-")
    try:
        pid = int(pid_str)
        if not born:
            born = file.read_text(encoding="utf-8").strip()
        return _lives([pid, born]) if born else bool(_stat(pid))
    except (OSError, ValueError):
        return False


def close_unused() -> None:
    """Hukommelsen er ved at slippe op: luk de rum, hvor programmet er færdigt. Et rum, der arbejder, passer selv sin tid."""
    for room in list_rooms():
        try:
            if room["state"] == "done" and not _used(room["ports"]) and not any(_exec_alive(f) for f in (ROOT / room["name"]).glob("koer-*")):
                stop(room["name"], "programmet var færdigt, og hukommelsen var ved at slippe op")
        except (RoomError, OSError, ValueError):
            continue


def _place(kind: str, count: int) -> tuple[int, int]:
    """Venter på en ledig plads. Den slippes af sig selv, når den, der har den, er væk."""
    end, told = time.monotonic() + QUEUE_S, False
    while ram_guard.level() >= 2:
        if not told:
            told = True
            print("Der er ikke meget hukommelse tilbage. Venter på plads …", file=sys.stderr, flush=True)
        if time.monotonic() > end:
            raise RoomError("Hukommelsen er næsten brugt op, så der kan ikke startes en prøve lige nu. Luk det, du ikke bruger, og prøv igen senere.")
        time.sleep(1)
    told = False
    while True:
        for i in range(count):
            fd = os.open(_root() / ".plads" / f"{kind}-{i}", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return i, fd
            except OSError:
                os.close(fd)
        if not told:
            told = True
            print("Alle pladser er optaget. Venter på en ledig …", file=sys.stderr, flush=True)
        if time.monotonic() > end:
            raise RoomError("Der blev ikke en ledig plads. Luk et rum, du ikke bruger længere, og prøv igen.")
        time.sleep(1)


def _ports(count: int) -> list[int]:
    lock_path = _root() / ".plads" / ".ports.lock"
    res_path = _root() / ".plads" / ".ports.json"
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = time.time()
        try:
            reserved = {int(k): float(v) for k, v in json.loads(res_path.read_text(encoding="utf-8")).items() if float(v) > now}
        except (OSError, ValueError, AttributeError):
            reserved = {}
        taken = {p for r in list_rooms() for p in r["ports"]} | set(reserved)
        socks: list[socket.socket] = []
        ports: list[int] = []
        try:
            for _ in range(count * 10 + 100):
                if len(ports) >= count:
                    break
                s = socket.socket()
                socks.append(s)
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
                if port not in taken:
                    taken.add(port)
                    ports.append(port)
            if len(ports) < count:
                raise RoomError("Kunne ikke finde ledige porte til prøverummet")
        finally:
            for s in socks:
                try:
                    s.close()
                except OSError:
                    pass
        for p in ports:
            reserved[p] = now + 15.0
        _write(res_path, reserved)
        return ports


def _base_env() -> dict[str, str]:
    """Kun det nødvendige. Hubbens egne koder og nøgler i miljøet følger ikke med ind i et rum."""
    return {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ", "TERM", "USER", "LOGNAME") if k in os.environ}


def _room_env(room: dict[str, Any]) -> dict[str, str]:
    folder = ROOT / room["name"]
    ports = {f"PORT{i + 1 if i else ''}": str(p) for i, p in enumerate(room["ports"])}
    return {**_base_env(), "HOME": str(folder / "hjem"), "TMPDIR": str(folder / "tmp"), "TMUX_TMPDIR": str(folder / "tmp"),
            "AI_HUB_DATA_DIR": str(folder / "hjem" / "data"), "AI_HUB_LIVE_DATA": room.get("live") or str(LIVE_DATA),  # en prøvehub får sine egne data
            "AI_HUB_RUN_DIR": str(folder / "run"),  # ellers deler en prøvehub pid-filer med den rigtige og kan stoppe dens Tailscale
            "AI_HUB_WHISPER_CACHE": str(Path(room.get("live") or LIVE_DATA) / "whisper-models"),  # talemodellen på 2 GB hentes ikke forfra
            "HOST": "127.0.0.1", **ports, "URL": f"http://127.0.0.1:{room['ports'][0]}", "RUM": str(folder), **room["env"], MARK: str(folder)}


def guard_live_data() -> None:
    """En hub, der prøves i et rum, må aldrig skrive i den rigtige hubs data, heller ikke når mappen er skrevet i kommandoen."""
    if not os.environ.get(MARK):
        return
    data = Path(os.environ.get("AI_HUB_DATA_DIR") or LIVE_DATA).resolve()
    for live in (LIVE_DATA, Path(os.environ.get("AI_HUB_LIVE_DATA") or LIVE_DATA)):
        if data.is_relative_to(live.resolve()):
            raise SystemExit(f"Hubben starter ikke: et prøverum må ikke bruge den rigtige hubs data ({data}). "
                             "Fjern AI_HUB_DATA_DIR fra kommandoen, så bruger hubben rummets egen mappe.")


def start(name: str, command: list[str], *, about: str = "", copy: str = "", inside: str = "", memory: int = MEMORY,
          idle: int = IDLE, life: int = LIFE, env: dict[str, str] | None = None, replace: bool = False) -> dict[str, Any]:
    folder = _room(name)
    if not command:
        raise RoomError("Skriv, hvad der skal startes: proeverum start <navn> -- <kommando>")
    if os.path.basename(command[0].split()[0] if command[0].split() else "") in ("docker", "podman"):
        raise RoomError("Et prøverum kan ikke køre containere, og de må ikke startes på serveren. Brug Docker inde i Linux-testmaskinen: "
                        "testmaskine exec linux \"docker run …\"")
    for given in (copy, inside):
        if given and not Path(given).is_dir():
            raise RoomError(f"Mappen findes ikke: {given}")
    memory, life = max(100, min(memory, MEMORY_MAX)), max(1, min(life, LIFE_MAX))
    idle = max(1, min(idle, life))
    owner, agent = _agent()
    old = _read(name)
    if _lives(old.get("keeper")):
        if old["owner"] != owner:
            raise RoomError(f"En anden bruger allerede navnet {name}. Vælg et andet.")
        if not replace:  # hjælpere i samme samtale kan ikke kendes fra hinanden
            raise RoomError(f"Der er allerede et rum, der hedder {name}. Vælg et andet navn, eller skriv --replace for at lukke det og starte forfra.")
        stop(name)
    sweep()
    place, fd = _place("rum", ROOMS)
    making = -1
    try:
        if full := _too_much([], memory):
            raise RoomError(f"Rummet kan ikke startes, fordi {full}.")
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            raise RoomError(f"En anden bruger allerede navnet {name}. Vælg et andet.") from None
        making = _hold_folder(folder, wait=True)
        return _make(folder, fd, copy, {
            "name": name, "about": about.strip()[:120], "agent": agent, "owner": owner, "command": command, "place": place,
            "cwd": str(Path(inside).resolve() if inside else folder / "mappe"), "memory": memory, "idle": idle, "life": life,
            "env": env or {}, "state": "run", "live": os.environ.get("AI_HUB_DATA_DIR") or str(LIVE_DATA)})
    finally:
        os.close(fd)
        if making >= 0:
            os.close(making)


def _make(folder: Path, fd: int, copy: str, order: dict[str, Any]) -> dict[str, Any]:
    name = order["name"]
    try:
        (ROOT / ".slut" / name).unlink(missing_ok=True)
        for sub in ("hjem", "tmp", "mappe", "run"):
            (folder / sub).mkdir(mode=0o700)
        # Hjælpekommandoerne i rummet skal stadig finde den udgave, der kører
        live = Path(os.environ.get("AI_HUB_RUN_DIR", "/run/ai-hub")) / "active"
        if live.exists():
            (folder / "run" / "active").symlink_to(live.resolve())
        if copy:
            # Med rummets egne grænser, og stoppes kommandoen, stopper kopien også
            if _here(["cp", "-a", "--reflink=auto", f"{Path(copy).resolve()}/.", str(folder / "mappe")], {**_base_env(), MARK: str(folder)},
                     place=order["place"], memory=order["memory"], seconds=1800):
                raise RoomError(f"Mappen kunne ikke kopieres: {copy}")
        order.update(ports=_ports(3), since=time.time())
        with (folder / "log").open("ab") as log:
            holder = subprocess.Popen([sys.executable, "-P", "-m", "app.rooms", "_vogt"], stdin=subprocess.PIPE, stdout=log, stderr=log,
                                      cwd="/", start_new_session=True, pass_fds=(fd,),
                                      env={**_base_env(), "PYTHONPATH": os.environ.get("PYTHONPATH", ""), "AI_HUB_ROOMS_DIR": str(ROOT)})
        holder.stdin.write(json.dumps(order).encode())
        holder.stdin.close()
    except BaseException:
        _wipe(folder)
        raise
    end = time.monotonic() + 10
    while time.monotonic() < end and holder.poll() is None and not (room := _read(name)):
        time.sleep(0.05)
    room = _read(name)
    if not room:
        why = _farewell(name) or "Rummet kunne ikke startes"
        if holder.poll() is None:
            holder.terminate()
            try:
                holder.wait(3)
            except subprocess.TimeoutExpired:
                holder.kill()
                holder.wait()
        _end(lambda: _marked(folder), 1)
        _wipe(folder)
        raise RoomError(why)
    return room


def _used(ports: list[int]) -> bool:
    """Har nogen brugt rummet lige nu eller inden for det sidste minut? Så længe husker systemet en lukket forbindelse, men kun hos den, der lukkede."""
    want = tuple(f":{port:04X}" for port in ports)
    for file in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            for line in Path(file).read_text().splitlines()[1:]:
                part = line.split()
                if part[3] in ("01", "06") and (part[1].endswith(want) or part[2].endswith(want)):
                    return True
        except OSError:
            continue
    return False


def _hold() -> None:
    """Vogteren. Kører, til rummet er lukket."""
    room = json.loads(sys.stdin.buffer.read())
    folder = ROOT / room["name"]
    why: list[str] = []

    def told(*_: Any) -> None:
        try:
            why.append((folder / "hvorfor").read_text(encoding="utf-8") or "det blev stoppet")
        except OSError:
            why.append("det blev stoppet")

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, told)
    _adopt()
    try:
        _keep(room, folder, why)
    except OSError as exc:
        print(exc, flush=True)
        why.append("dets mappe blev slettet" if not (folder / "rum.json").exists() else "der skete en fejl")
    finally:
        _close(room, folder, why[0] if why else "der skete en fejl")


def _keep(room: dict[str, Any], folder: Path, why: list[str]) -> None:
    me, touched, command = os.getpid(), folder / "brugt", room["command"]
    touched.touch()
    try:
        # Én tekst er en linje til skallen, flere ord er et program med dets valg
        proc = _spawn(["bash", "-c", command[0]] if len(command) == 1 else command, room["place"], cwd=room["cwd"], env=_room_env(room), stdin=subprocess.DEVNULL)
    except OSError as exc:
        print(exc, flush=True)
        why.append("programmet kunne ikke startes")
        return
    room["keeper"] = _ident(me)
    _write(folder / "rum.json", room)
    begun, last, turn, ended = time.time(), time.time(), 0, 0.0
    while not why:
        time.sleep(0.25)
        turn += 1
        if turn % 4:
            continue
        now = time.time()
        code = proc.poll()
        _reap(proc.pid)
        family = _below(me)
        all_pids = list(dict.fromkeys([*family, *_marked(folder)]))
        if _read(room["name"]).get("keeper") != room["keeper"]:  # en anden kan allerede have lavet et nyt med samme navn
            why.append("dets mappe blev slettet")
            return
        if room["state"] == "run" and code is not None and not family:
            room.update(state="done", code=code)
            _write(folder / "rum.json", room)
            ended = now
        if (turn % 8 == 0 or len(all_pids) > PROCESSES) and (much := _too_much(all_pids, room["memory"])):
            why.append(much)
        if turn % 40 == 0:
            if (folder / "log").stat().st_size > LOG_MAX:
                os.truncate(folder / "log", 0)
            if _used(room["ports"]) or any(_exec_alive(f) for f in folder.glob("koer-*")):
                last = now
        last = max(last, touched.stat().st_mtime)
        if room["owner"] and not _lives(room["owner"]):
            why.append("agenten er færdig")
        elif now - begun > room["life"] * 60:
            why.append(f"det havde kørt i {room['life']} minutter")
        elif now - last > room["idle"] * 60:
            why.append(f"det ikke var brugt i {room['idle']} minutter")
        elif ended and now - max(ended, last) > 600:
            why.append("programmet var færdigt")


def _close(room: dict[str, Any], folder: Path, why: str) -> None:
    me = os.getpid()
    _end(lambda: _below(me), 0 if len(_below(me)) > PROCESSES else 4)
    text = f"Rummet {room['name']} er lukket, fordi {why}.\n"
    ours = "keeper" not in room or not folder.exists() or _read(room["name"]).get("keeper") == room["keeper"]
    if ours:
        _end(lambda: _marked(folder), 1)  # det, der blev startet i rummet med exec eller run
    for step in (lambda: _tail(folder / "log", 60), lambda: ""):
        try:
            (ROOT / ".slut" / room["name"]).write_text(text + step(), encoding="utf-8")
            break
        except OSError:
            continue
    if ours:
        _wipe(folder)


def _tail(file: Path, lines: int) -> str:
    with file.open("rb") as f:
        f.seek(max(0, file.stat().st_size - 200_000))
        return "\n".join(f.read().decode("utf-8", "replace").splitlines()[-lines:])


def _here(cmd: list[str], env: dict[str, str], *, place: int, memory: int, seconds: int, room: str = "", cwd: str | None = None) -> int:
    """Kører noget færdigt i forgrunden med de samme grænser. Intet af det lever videre bagefter."""
    why: list[str] = []
    before = {sig: signal.signal(sig, lambda *_: why.append("Afbrudt")) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    _adopt()
    me, ident = os.getpid(), _ident(os.getpid())
    sign = (ROOT / room / (f"koer-{ident[0]}-{ident[1]}" if ident[1] else f"koer-{me}")) if room else None
    if sign:
        sign.write_text(ident[1], encoding="utf-8")
    try:
        proc = _spawn(cmd, place, env=env, cwd=cwd)
        end, check = time.monotonic() + seconds, 0.0
        while proc.poll() is None and not why:
            time.sleep(0.05)
            now = time.monotonic()
            if now > end:
                why.append(f"Stoppet efter {seconds} sekunder")
            elif now - check > 1:
                check = now
                if much := _too_much(_below(me), memory):
                    why.append(f"Stoppet, fordi {much}")
        code = proc.poll()
        if why:
            print(why[0], file=sys.stderr, flush=True)
        return 124 if code is None else code if code >= 0 else 128 - code
    finally:
        _end(lambda: _below(me), 0 if len(_below(me)) > PROCESSES else 2 if why else 0.3)
        for sig, old in before.items():
            signal.signal(sig, old)
        if sign and sign.parent.is_dir():
            sign.unlink(missing_ok=True)
            (sign.parent / "brugt").touch()


# --- Browserne: hentes første gang og ligger i hubbens datamappe ---

_FONTS = ("fonts-liberation", "fonts-freefont-ttf", "fonts-noto-color-emoji")
_MORE = ("libgl1-mesa-dri", "libegl1", "glib-networking", "ca-certificates")


def _system_print() -> str:
    """Skifter Docker-billedet, kan der mangle andre biblioteker end sidst."""
    try:
        text = Path("/var/lib/dpkg/status").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return hashlib.sha256("\n".join(re.findall(r"^Package: .*", text, re.M)).encode()).hexdigest()[:16]


def _ready() -> bool | None:
    """True: klar. None: virker nok, men systemet er skiftet siden. False: mangler."""
    try:
        got = json.loads((STORE / "klar.json").read_text())
    except (OSError, ValueError):
        return False
    if got.get("playwright") != PLAYWRIGHT:
        return False
    return True if got.get("system") == _system_print() else None


def _do(text: str, cmd: list[str], **more: Any) -> str:
    if text:
        print(text, flush=True)
    done = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1500, **more)
    if done.returncode:
        raise RoomError(f"{text} Det gik galt: {(done.stderr or done.stdout).strip()[-600:]}")
    return done.stdout


def _install() -> None:
    """Pakkerne pakkes ud ved siden af browserne og installeres ikke, så hverken root eller et nyt Docker-billede er nødvendigt."""
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / ".laas").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if _ready():
            return
        node, env = STORE / "node", {**_base_env(), "HOME": str(STORE / "hent"), "PLAYWRIGHT_BROWSERS_PATH": str(STORE / "browsere")}
        (STORE / "hent").mkdir(exist_ok=True)
        node.mkdir(exist_ok=True)
        _do("Henter Playwright …", ["npm", "install", "--silent", "--no-audit", "--no-fund", "--prefix", str(node), f"playwright@{PLAYWRIGHT}"], env=env)
        _do("Henter Chromium og WebKit …", ["node", str(node / "node_modules/playwright/cli.js"), "install", "--only-shell", "chromium", "webkit"], env=env)
        for file in (STORE / "browsere").glob("webkit-*/minibrowser-wpe/MiniBrowser"):  # den glemmer ellers vores biblioteker
            text = file.read_text()
            shutil.rmtree(file.parent.with_name("minibrowser-gtk"), ignore_errors=True)  # bruges kun med en rigtig skærm
            file.write_text(re.sub(r'(export LD_LIBRARY_PATH="\$\{MYDIR\}/lib:\$\{MYDIR\}/sys/lib)"', r'\1${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"', text))
        system = dict(re.findall(r'^(\w+)="?([^"\n]*)', Path("/etc/os-release").read_text(), re.M))
        script = ("const d=require(process.argv[1]).deps[process.argv[2]];"
                  "if(d)console.log([...d.chromium,...d.webkit].join(' '))")
        arch = {"x86_64": "x64", "aarch64": "arm64"}.get(os.uname().machine, "")
        names = _do("Finder de biblioteker, der mangler …", ["node", "-e", script,
                    str(node / "node_modules/playwright-core/lib/server/registry/nativeDeps.js"), f"ubuntu{system.get('VERSION_ID')}-{arch}"], env=env).split()
        if not names:
            raise RoomError("Browserne kan ikke køre på dette system")
        hent = STORE / "hent" / "apt"
        for sub in ("lists/partial", "cache/archives/partial"):
            (hent / sub).mkdir(parents=True, exist_ok=True)
        apt = ["apt-get", "-qq", "-o", f"Dir::State::lists={hent}/lists", "-o", f"Dir::Cache={hent}/cache", "-o", "Debug::NoLocking=1",
               "-o", "Dir::Etc::sourceparts=/dev/null", "-o", "Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources"]
        _do("Henter listen over pakker …", [*apt, "update"], env=env)
        _do("Henter biblioteker og skrifter …", [*apt, "install", "-y", "--no-install-recommends", "--download-only", *names, *_MORE, *_FONTS], env=env)
        new = STORE / "bibliotek.ny"
        _wipe(new)
        new.mkdir()
        print("Pakker ud …", flush=True)
        for deb in sorted((hent / "cache/archives").glob("*.deb")):
            _do("", ["dpkg-deb", "-x", str(deb), str(new)])
        _settle(new)
        old = STORE / "bibliotek.gammel"
        _wipe(old)
        if (STORE / "bibliotek").exists():
            (STORE / "bibliotek").rename(old)
        new.rename(STORE / "bibliotek")
        _wipe(old)
        _wipe(STORE / "hent")
        _write(STORE / "klar.json", {"playwright": PLAYWRIGHT, "system": _system_print()})
        print("Browserne er klar.", flush=True)


def _settle(root: Path) -> None:
    """Det, en rigtig installation ellers ville have gjort færdigt."""
    for sub in ("usr/share/doc", "usr/share/man", "usr/share/locale", "usr/share/iso-codes", "usr/share/xml", "usr/lib/systemd", "usr/share/sounds", "usr/share/icons", "var"):
        shutil.rmtree(root / sub, ignore_errors=True)
    if (root / "lib").is_dir():  # enkelte pakker bruger stadig den gamle placering
        shutil.copytree(root / "lib", root / "usr/lib", symlinks=True, dirs_exist_ok=True)
        shutil.rmtree(root / "lib")
    for folder, dirs, files in os.walk(root):
        for name in (*dirs, *files):
            link = Path(folder, name)
            if link.is_symlink() and (to := os.readlink(link)).startswith("/") and (root / to.lstrip("/")).exists():
                link.unlink()
                link.symlink_to(os.path.relpath(root / to.lstrip("/"), folder))
    arch = root / "usr/lib" / f"{os.uname().machine}-linux-gnu"
    tool = next((t for t in (arch / "glib-2.0/glib-compile-schemas", Path("/", arch.relative_to(root), "glib-2.0/glib-compile-schemas")) if t.is_file()), None)  # er den i systemet i forvejen, bliver den ikke hentet
    if tool and (root / "usr/share/glib-2.0/schemas").is_dir():
        _do("", [str(tool), str(root / "usr/share/glib-2.0/schemas")], env={**os.environ, "LD_LIBRARY_PATH": str(arch)})  # uden dem kan WebKit ikke gå på nettet
    home = STORE / "bibliotek"  # den endelige plads
    (root / "fonts.conf").write_text(
        '<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n<fontconfig>\n'
        f'<dir>{home}/usr/share/fonts</dir><dir>/usr/share/fonts</dir>\n<cachedir prefix="xdg">fontconfig</cachedir>\n'
        f'<include ignore_missing="yes">{home}/etc/fonts/conf.d</include>\n'
        '<alias><family>monospace</family><prefer><family>Liberation Mono</family></prefer></alias>\n</fontconfig>\n', encoding="utf-8")


def browser_env() -> dict[str, str]:
    lib = STORE / "bibliotek"
    arch = lib / "usr/lib" / f"{os.uname().machine}-linux-gnu"
    return {"PLAYWRIGHT_BROWSERS_PATH": str(STORE / "browsere"), "NODE_PATH": str(STORE / "node/node_modules"),
            "LD_LIBRARY_PATH": ":".join(str(arch / s) for s in ("", "blas", "lapack", "pulseaudio", "libproxy")),
            "FONTCONFIG_FILE": str(lib / "fonts.conf"), "XDG_DATA_DIRS": f"{lib}/usr/share:/usr/share", "XKB_CONFIG_ROOT": f"{lib}/usr/share/X11/xkb",
            "GSETTINGS_BACKEND": "memory", "GIO_MODULE_DIR": f"{arch}/gio/modules", "GST_PLUGIN_SYSTEM_PATH_1_0": f"{arch}/gstreamer-1.0",
            "GST_PLUGIN_SCANNER": f"{arch}/gstreamer1.0/gstreamer-1.0/gst-plugin-scanner",
            "LIBGL_DRIVERS_PATH": f"{arch}/dri", "GBM_BACKENDS_PATH": f"{arch}/gbm", "__EGL_VENDOR_LIBRARY_DIRS": f"{lib}/usr/share/glvnd/egl_vendor.d"}


def ensure_browsers() -> None:
    """Hentningen kører for sig selv, så den bliver færdig, også hvis den, der venter, giver op."""
    ready = _ready()
    for folder in (STORE / "browsere").glob("*-*"):
        # Playwright leder kun i systemets mapper og ville ellers sige, at bibliotekerne mangler
        (folder / "DEPENDENCIES_VALIDATED").touch()
    if ready:
        return
    print("Browserne hentes første gang. Det tager et par minutter.", file=sys.stderr, flush=True)
    done = subprocess.run([sys.executable, "-P", "-m", "app.rooms", "browsers"], stdin=subprocess.DEVNULL, stdout=sys.stderr, start_new_session=True)
    if done.returncode and ready is False:
        raise RoomError("Browserne kunne ikke hentes. Er der forbindelse til nettet? Prøv igen.")


def browse(target: str, cmd: list[str], *, seconds: int, env: dict[str, str]) -> int:
    """Kører et node-program, der kan bruge Playwright. `target` er et rum eller en adresse."""
    name = "" if "://" in target else target
    room = _need(name) if name else None
    ensure_browsers()
    place, _fd = _place("browser", BROWSERS)
    folder = ROOT / ".browser" / "{}-{}".format(*_ident(os.getpid()))  # navnet siger, hvem der ejer den, hvis vi bliver slået ned (se sweep)
    tmp = str(folder)
    try:
        folder.mkdir(mode=0o700)
        with (STORE / ".laas").open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            full = {**(_room_env(room) if room else {**_base_env(), "URL": target}), **browser_env(), "HOME": tmp, "TMPDIR": tmp, "XDG_RUNTIME_DIR": tmp, **env}
            full["NODE_PATH"] = ":".join(x for x in (env.get("NODE_PATH"), browser_env()["NODE_PATH"]) if x)
            full[MARK] = str(ROOT / name) if room else tmp
            return _here(cmd, full, place=ROOMS + place, memory=BROWSER_MEMORY, seconds=seconds, room=name)
    finally:
        os.close(_fd)
        _wipe(folder)


_SHOT = """const pw = require('playwright'); const o = JSON.parse(process.argv[1]);
(async () => {
  const b = await pw[o.engine].launch();
  const c = await b.newContext({ viewport: { width: o.width, height: o.height }, deviceScaleFactor: o.phone ? 2 : 1, hasTouch: o.phone, isMobile: o.phone,
    colorScheme: o.dark ? 'dark' : 'light', locale: 'da-DK', timezoneId: process.env.TZ || 'Europe/Copenhagen' });
  const p = await c.newPage(); p.on('pageerror', (e) => console.log('Fejl på siden:', e.message));
  await p.goto(o.url, { waitUntil: 'load', timeout: 30000 });
  await p.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {});
  await p.screenshot({ path: o.file, fullPage: o.full }); console.log(o.file); await b.close();
})().catch((e) => { console.error(e.message); process.exit(1); });"""

# --- Til agenterne ---

SKILL_ID = "proeverum"
SKILL_ABOUT = "Brug når et program, en server eller en webside skal prøves eller ses i en browser. Alt kører inde i hubben og ryddes væk bagefter."
SKILL = f"""Prøv ting i et prøverum. Det kører inde i hubben med sin egen mappe, sin egen HOME og sin egen port, og alt ryddes væk bagefter. Lav aldrig selv en container på serveren for at prøve noget.

- `proeverum start <navn> --om "<hvad du prøver>" -- '<kommando>'` starter et program og venter, til det svarer. Porten står i `$PORT`, og programmet skal lytte på 127.0.0.1. Brug enkelte anførselstegn, så `$PORT` først bliver læst i rummet. Mere: `--copy <mappe>` lægger en kopi af mappen i rummet, `--in <mappe>` kører direkte i mappen, `--env A=B`, `--memory <MB>` (ellers {MEMORY}), `--idle <minutter>` (ellers {IDLE}), `--life <minutter>` (ellers {LIFE}). Er navnet i brug, bliver du bedt om et andet. Er det dit eget gamle rum, lukker `--replace` det først. Arbejder flere hjælpere samtidig, så giv hvert rum sit eget navn.
- `proeverum list` viser rummene med adresse og mappe.
- `proeverum log <navn> [linjer]` viser, hvad programmet har skrevet, og hvorfor et rum lukkede.
- `proeverum ports <navn>` viser de allokerede porte (`PORT`, `PORT2`, `PORT3`).
- `proeverum exec <navn> '<kommando>' [sekunder]` kører en kommando i rummet. Det, den efterlader i baggrunden, bliver lukket.
- `proeverum screenshot <navn eller adresse> <fil.png> [--path /side] [--phone] [--dark] [--full] [--webkit]` tager et billede af siden.
- `proeverum run <navn eller adresse> chromium|webkit <script.js> [sekunder]` kører dit eget Playwright-script med node. Adressen står i `process.env.URL` og browserens navn i `process.env.ENGINE`: `const pw = require('playwright'); const b = await pw[process.env.ENGINE].launch();`. WebKit er den, der ligner iPhone.
- `proeverum stop <navn>` lukker rummet. Gør det, så snart du er færdig.

Godt at vide:
- Rummet lukker også selv, når du er færdig med dit svar, når det ikke bliver brugt, eller når det bruger for meget. Filer, du vil beholde, skal gemmes uden for rummet.
- Højst {ROOMS} rum og {BROWSERS} browsere kører ad gangen. Er der fuldt, venter kommandoen.
- Browserne hentes første gang, de skal bruges. Det tager et par minutter.
- Skal det prøves på en rigtig Windows eller Linux, installeres med root eller køre i en container, så brug `testmaskine`. Docker kører inde i Linux-testmaskinen og aldrig direkte på serveren."""

USAGE = "proeverum start | list | log | ports | exec | screenshot | run | stop\nSe hvordan med: proeverum help"


def _options(args: list[str], values: tuple[str, ...], flags: tuple[str, ...] = ()) -> tuple[dict[str, Any], list[str]]:
    """Valgene må stå hvor som helst før `--`."""
    got: dict[str, Any] = {"env": {}}
    rest: list[str] = []
    todo = list(args)
    while todo:
        word = todo.pop(0)
        if word == "--":
            return got, rest + todo
        key = word[2:]
        if word.startswith("--") and key in flags:
            got[key] = True
        elif word.startswith("--") and key in values:
            if not todo:
                raise RoomError(f"{word} mangler en værdi")
            value = todo.pop(0)
            if key == "env":
                name, eq, text = value.partition("=")
                if not eq:
                    raise RoomError("Skriv --env NAVN=værdi")
                got["env"][name] = text
            else:
                got[key] = value
        elif word.startswith("--"):
            raise RoomError(f"Ukendt valg: {word}")
        else:
            rest.append(word)
    return got, rest


def _number(text: Any) -> int:
    try:
        return int(text)
    except ValueError:
        raise RoomError(f"Skulle være et tal: {text}") from None


def _answers(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


def _start_and_wait(args: list[str]) -> int:
    got, rest = _options(args, ("om", "copy", "in", "env", "memory", "idle", "life", "wait"), ("replace",))
    if not rest:
        raise RoomError("Skriv: proeverum start <navn> -- '<kommando>'")
    room = start(rest[0], rest[1:], about=got.get("om", ""), copy=got.get("copy", ""), inside=got.get("in", ""), env=got["env"], replace="replace" in got,
                 **{k: _number(got[k]) for k in ("memory", "idle", "life") if k in got})
    name, port = room["name"], room["ports"][0]
    end = time.monotonic() + _number(got.get("wait", 40))
    while time.monotonic() < end and not _answers(port):
        now = _read(name)
        if not _lives(now.get("keeper")):
            raise RoomError(_farewell(name) or "Rummet lukkede")
        if now["state"] == "done":
            print(_tail(ROOT / name / "log", 40))
            print(f"Programmet er færdigt (slutkode {now['code']}). Mappe: {ROOT / name / 'mappe'}")
            return 1 if now["code"] else 0
        time.sleep(0.2)
    print(f"http://127.0.0.1:{port}" if _answers(port) else f"Det kører, men svarer ikke på port {port} endnu. Se: proeverum log {name}")
    print(f"Mappe: {room['cwd']}")
    return 0


def main(args: list[str]) -> int:
    what, rest = (args[0], args[1:]) if args else ("", [])
    if what == "_vogt":
        _hold()
    elif what == "browsers":
        _install()
    elif what == "start":
        return _start_and_wait(rest)
    elif what == "list":
        sweep()
        rooms = list_rooms()
        for r in rooms:
            print(f"{r['name']}: {'kører' if r['state'] == 'run' else 'færdig'}, http://127.0.0.1:{r['ports'][0]}, mappe {ROOT / r['name'] / 'mappe'}{', ' + r['about'] if r['about'] else ''}")
        if not rooms:
            print("Der er ingen prøverum i gang.")
    elif what == "log" and rest:
        if _lives(_read(rest[0]).get("keeper")):
            (ROOT / rest[0] / "brugt").touch()
            print(_tail(ROOT / rest[0] / "log", _number(rest[1]) if len(rest) > 1 else 60))
        elif farewell := _farewell(rest[0]):
            print(farewell)
        else:
            _need(rest[0])
    elif what == "ports" and rest:
        room = _need(rest[0])
        for i, p in enumerate(room["ports"]):
            print(f"PORT{i + 1 if i else ''}={p}")
    elif what == "exec" and len(rest) > 1:
        room = _need(rest[0])
        return _here(["bash", "-c", rest[1]], _room_env(room), place=room["place"], memory=room["memory"], seconds=_number(rest[2]) if len(rest) > 2 else 600,
                     room=room["name"], cwd=room["cwd"])
    elif what == "run" and len(rest) > 2:
        got, (target, engine, script, *secs) = _options(rest, ("env",))
        if engine not in ("chromium", "webkit"):
            raise RoomError("Browseren skal være chromium eller webkit")
        if not Path(script).is_file():
            raise RoomError(f"Filen findes ikke: {script}")
        return browse(target, ["node", script], seconds=_number(secs[0]) if secs else 120, env={"ENGINE": engine, **got["env"]})
    elif what == "screenshot" and len(rest) > 1:
        got, more = _options(rest, ("path", "width", "height"), ("phone", "dark", "full", "webkit"))
        if len(more) != 2:
            raise RoomError("Skriv: proeverum screenshot <navn eller adresse> <fil.png>")
        target, file = more
        phone = bool(got.get("phone"))
        url = target if "://" in target else f"http://127.0.0.1:{_need(target)['ports'][0]}"
        wish = {"url": url + (got.get("path") or ""), "file": str(Path(file).resolve()), "engine": "webkit" if got.get("webkit") else "chromium", "phone": phone,
                "dark": bool(got.get("dark")), "full": bool(got.get("full")), "width": _number(got.get("width", 402 if phone else 1280)), "height": _number(got.get("height", 874 if phone else 800))}
        return browse(target, ["node", "-e", _SHOT, json.dumps(wish)], seconds=90, env={})
    elif what == "stop" and rest:
        for name in rest:
            print(f"{name} er lukket." if stop(name) else f"{name} kørte ikke.")
    elif what == "help":
        print(SKILL)
    else:
        print(USAGE)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RoomError, OSError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
