"""Lukket rum til en gæst med »Hjælp mig«: agentens hænder er inde i rummet, og dens login er udenfor.

Claude kører som i almindelig chat uden egne værktøjer til filer og kommandoer. Den får fire værktøjer herfra, og alt, de gør, sker som
en bruger uden rettigheder (gaest1, gaest2 …), i en kopi af det projekt, ejeren valgte, og uden net. Loginet når derfor aldrig rummet.

Tre dele, kun med Pythons eget bibliotek:
- hubben: lav, koer, aendringer og slut
- vagten (root): startes med sudo for hvert kald. Den låser, skifter bruger, holder øje og rydder op. Forsvinder den, der bad om det, stopper alt
- vaerktoejer (mcp): startes af Claude og sender dens kald videre til vagten
"""
from __future__ import annotations

import base64
import ctypes
import errno
import fcntl
import grp
import hashlib
import io
import json
import os
import pwd
import re
import resource
import select
import shutil
import signal
import struct
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from app import rooms

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
STORE = DATA_DIR / "gaesterum"  # hvordan filerne så ud, da gæsten fik dem, og det, en gæst nåede at ændre
ROOT = Path("/var/lib/ai-hub-gaest")  # uden for de mapper, der bliver låst
MINE = hashlib.sha256(str(DATA_DIR.resolve()).encode()).hexdigest()[:8]  # en anden hub i samme container rydder ikke vores op
GID = 23000
UIDS = range(23001, 23009)  # én bruger pr. rum, så to gæster ikke kan røre hinanden
MEMORY = 3000  # MB
OUT = 30_000
WAIT, WAIT_MAX = 120, 600  # sekunder
FILES_MAX, SIZE_MAX, FILE_MAX = 20_000, 500 << 20, 50 << 20
SHOW_MAX = 2_000_000  # så store filer kan ses og hentes ind (changes.MAX_FILE)
FETCH_MAX = 60 << 20
KEEP = 30 * 86400
SKIP = {"node_modules", "__pycache__", "venv"}
# Navne, der plejer at gemme på nøgler. Skjulte filer (.env, .git) kommer heller ikke med.
_SECRET = re.compile(
    r"(?i)(?:^|[._-])(?:secrets?|credentials?|passwords?|passwd|adgangskoder?|kodeord|tokens?)(?:[._-].*)?\.(?:json|ya?ml|toml|ini|env|txt|conf|cfg|csv)$"
    r"|^(?:hub\.env|auth\.json|guests\.json|machines\.json|browsers\.json|push\.json|config\.toml|secrets\.ya?ml|master\.key)$"
    r"|\.(?:pem|key|p12|pfx|kdbx|keystore|jks|ovpn|gpg|ppk|db|sqlite|sqlite3|tfstate)(?:-(?:wal|shm|journal))?$"
    r"|\.tfstate\.backup$"
    r"|^id_(?:rsa|dsa|ecdsa|ed25519)"
)
_START = "import sys; sys.path.insert(0, sys.argv[1]); from app import gaesterum; gaesterum."
_APP = str(Path(__file__).resolve().parent.parent)
# seccomp: [arkitektur, nummeret på socket, nummeret på mq_open]
_ARCH = {"x86_64": (0xC000003E, 41, 240), "aarch64": (0xC00000B7, 198, 180)}
# System V-IPC (delt hukommelse, semaforer og beskedkøer) er fælles for alle rum og bliver liggende til den næste gæst med samme bruger.
# Alle kaldene er med, for et nummer kan gættes, og noget kan ligge der fra før.
_SYSV = {"x86_64": (29, 30, 31, 64, 65, 66, 67, 68, 69, 70, 71, 220), "aarch64": tuple(range(186, 198))}
# /proc viser, hvad alle andre programmer er startet med, også ejerens beskeder. /dev/mqueue er fælles for alle rum og bliver ikke tømt.
# I /dev/pts kan en gæst åbne sin egen terminal for alle.
_KERNEL = ("/proc", "/dev/mqueue", "/dev/pts")


class RumFejl(RuntimeError):
    """En fejl med en tekst, der kan vises."""


# --- Vagten: kører som root ---

def _closed(extra: list[str]) -> list[str]:
    """Mapper, rummet ikke må kunne åbne: alt i roden, der ikke er selve systemet, og hubbens egne."""
    system = {"bin", "boot", "dev", "etc", "lib", "lib32", "lib64", "libx32", "proc", "sbin", "sys", "usr", "var"}
    top = [e.path for e in os.scandir("/") if e.is_dir(follow_symlinks=False) and e.name.split(".")[0] not in system]
    return sorted({p for p in (*top, *_KERNEL, "/dev/shm", "/var/tmp", *map(os.path.realpath, extra)) if os.path.isdir(p)})


def _deny(path: str) -> None:
    """Lukker selve mappen for gæsternes gruppe. Alle andre har de samme rettigheder som før, og filerne i den røres ikke."""
    name, st = "system.posix_acl_access", os.stat(path)
    if path in _KERNEL:  # de har ingen adgangslister. Gruppen ejer dem i stedet og har ingen rettigheder; alle andre har dem, de havde
        if st.st_gid != GID or st.st_mode & 0o070:
            try:
                os.chown(path, -1, GID)
                os.chmod(path, st.st_mode & 0o7707)
            except OSError:  # _sealed afgør, om den er lukket alligevel
                pass
        return
    try:
        raw = os.getxattr(path, name)
        rows = [struct.unpack_from("<HHI", raw, at) for at in range(4, len(raw), 8)]
    except OSError:
        rows = [(1, st.st_mode >> 6 & 7, 0xFFFFFFFF), (4, st.st_mode >> 3 & 7, 0xFFFFFFFF), (0x20, st.st_mode & 7, 0xFFFFFFFF)]
    if (8, 0, GID) in rows:
        return
    rows = [r for r in rows if (r[0], r[2]) != (8, GID)] + [(8, 0, GID)]
    if not any(r[0] == 0x10 for r in rows):
        rows.append((0x10, st.st_mode >> 3 & 7, 0xFFFFFFFF))
    try:
        os.setxattr(path, name, struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *r) for r in sorted(rows, key=lambda r: (r[0], r[2]))))
    except OSError:  # drevet kan det ikke. _sealed afgør, om mappen er lukket alligevel
        pass


def _only(room: Path, uid: int) -> None:
    """Af gæsterne kan kun rummets egen komme ind i det, også når den har åbnet sine mapper for alle. Andre har de rettigheder, 0711 giver."""
    name, none = "system.posix_acl_access", 0xFFFFFFFF
    rows = [(1, 7, none), (2, 1, uid), (4, 1, none), (8, 0, GID), (0x10, 1, none), (0x20, 1, none)]
    want = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *r) for r in rows)
    try:
        if os.getxattr(room, name, follow_symlinks=False) == want:
            return
    except OSError:
        pass
    try:
        os.setxattr(room, name, want, follow_symlinks=False)
    except OSError:
        raise RumFejl("Rummet kan ikke låses for andre gæster på denne server") from None


def _become(uid: int) -> None:
    os.setgroups([])
    os.setresgid(GID, GID, GID)
    os.setresuid(uid, uid, uid)


def _sealed(uid: int, closed: list[str]) -> None:
    """Prøver selv dørene som gæstens bruger. Er én åben, kører der intet."""
    read, write = os.pipe()
    pid = os.fork()
    if not pid:
        try:
            _become(uid)
            os.write(write, "\n".join(p for p in closed if any(os.access(p, how) for how in (os.R_OK, os.W_OK, os.X_OK))).encode() + b"\0")
        finally:
            os._exit(0)
    os.close(write)
    with open(read, "rb") as f:
        said = f.read()
    os.waitpid(pid, 0)
    if said != b"\0":
        raise RumFejl(f"Rummet kan ikke låses på denne server ({said.decode(errors='replace').strip(chr(0)) or 'prøven fejlede'})")


def _no_net() -> None:
    """Fjerner muligheden for at åbne en forbindelse, også til serveren selv. Gælder alt, der startes herfra, og kan ikke fortrydes."""
    arch, sock, queue = _ARCH[os.uname().machine]
    deny, allow = 0x00050000, 0x7FFF0000
    code = [
        (0x20, 0, 0, 4), (0x15, 1, 0, arch), (0x06, 0, 0, 0x80000000),
        (0x20, 0, 0, 0), (0x35, 0, 1, 0x40000000), (0x06, 0, 0, deny | 1),
        (0x15, 0, 1, sock), (0x06, 0, 0, deny | 13),
        (0x15, 0, 1, queue), (0x06, 0, 0, deny | 13),  # beskedkøer åbnes uden om mappen /dev/mqueue
        (0x15, 0, 1, 425), (0x06, 0, 0, deny | 38),  # io_uring kan ellers åbne forbindelser uden om socket
        (0x06, 0, 0, allow),
    ]
    code[-1:-1] = [c for n in _SYSV[os.uname().machine] for c in ((0x15, 0, 1, n), (0x06, 0, 0, deny | 38))]
    raw = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *c) for c in code))

    class Program(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    prog = Program(len(code), ctypes.addressof(raw))
    if rooms._libc.prctl(38, 1, 0, 0, 0) or rooms._libc.prctl(22, 2, ctypes.byref(prog), 0, 0):  # 38: sudo og lignende virker heller ikke
        raise OSError("kunne ikke låse nettet")


def _users() -> None:
    try:
        grp.getgrgid(GID)
    except KeyError:
        subprocess.run(["groupadd", "-g", str(GID), "gaest"], check=True, capture_output=True)
    for i, uid in enumerate(UIDS, 1):
        try:
            pwd.getpwuid(uid)
        except KeyError:
            subprocess.run(["useradd", "-M", "-N", "-g", str(GID), "-u", str(uid), "-d", "/nonexistent", "-s", "/usr/sbin/nologin", f"gaest{i}"], check=True, capture_output=True)


def _owner_of(room: str) -> int:
    """Rummets bruger. Root rører kun mapper, vagten selv har lavet."""
    path = Path(room)
    if path.parent.parent != ROOT or ".." in path.parts or path.is_symlink():
        raise RumFejl("Rummet findes ikke")
    try:
        if path.lstat().st_uid in UIDS:  # lavet af en ældre udgave, hvor gæsten ejede selve rummet og kunne bytte mapperne i det ud
            os.chown(path, 0, 0, follow_symlinks=False)
            path.chmod(0o711)
        uid = (path / "projekt").lstat().st_uid
    except OSError:
        raise RumFejl("Rummet findes ikke længere") from None
    if uid not in UIDS:
        raise RumFejl("Rummet findes ikke")
    _only(path, uid)
    return uid


def _slay(uid: int) -> None:
    """Stopper alt, gæstens bruger har kørende, på én gang, så intet kan nå at starte en ny imens."""
    for _ in range(200):
        pid = os.fork()
        if not pid:
            done = 1
            try:
                _become(uid)
                os.kill(-1, signal.SIGKILL)
                done = 0
            except ProcessLookupError:  # der var ikke noget
                done = 0
            finally:
                os._exit(done)
        if os.waitpid(pid, 0)[1] == 0:
            return
        # gæstens egne programmer kan nå at slå den ned først, for de er samme bruger
    raise RumFejl("Gæstens programmer kunne ikke stoppes")


def _childless() -> bool:
    """Rydder døde børn væk. Vi arver alt, der løsriver sig, så uden børn er der heller ikke noget længere nede."""
    try:
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass
    except ChildProcessError:
        return True
    return False


def _clear(uid: int) -> None:
    """Stopper alt fra dette kald. Kun det, der bliver ved med at starte sig selv igen, koster også gæstens andre kald."""
    me, start = os.getpid(), time.monotonic()
    while not _childless():
        if time.monotonic() - start < 1:
            rooms._signal(rooms._below(me), signal.SIGKILL)
        elif time.monotonic() - start < 10:
            _slay(uid)
        else:
            raise RumFejl("Gæstens programmer kunne ikke stoppes")
        time.sleep(0.02)


def _make(ask: dict[str, Any]) -> dict[str, Any]:
    _users()
    for p in _closed(ask["closed"]):
        _deny(p)
    ROOT.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        taken = {p.lstat().st_uid for d in ROOT.glob("*/*") for p in (d, d / "projekt") if os.path.lexists(p)}
        uid = next((u for u in UIDS if u not in taken), 0)
        if not uid:
            raise RumFejl("Der er ikke plads til flere gæster i lukkede rum")
        _slay(uid)
        _sealed(uid, _closed(ask["closed"]))
        room = ROOT / ask["hub"] / ask["gid"]
        room.parent.mkdir(mode=0o755, exist_ok=True)
        room.mkdir(mode=0o711)  # root ejer rummet, så gæsten ikke kan bytte mapperne i det ud med genveje
        room.chmod(0o711)
        _only(room, uid)
        for sub in ("projekt", "hjem", "tmp", "vedhaeftet"):
            (room / sub).mkdir(mode=0o700)
            os.chown(room / sub, uid, GID)
    finally:
        os.close(fd)
    return {"room": str(room)}


def _wipe(ask: dict[str, Any]) -> dict[str, Any]:
    if not os.path.exists(ask["room"]):
        return {}
    uid = _owner_of(ask["room"])
    _slay(uid)
    shutil.rmtree(ask["room"], ignore_errors=True)  # følger ikke genveje
    if os.path.exists(ask["room"]):
        raise RumFejl("Rummet kunne ikke slettes")
    return {}


def _stop(ask: dict[str, Any]) -> dict[str, Any]:
    _slay(_owner_of(ask["room"]))
    return {}


def _run(ask: dict[str, Any]) -> dict[str, Any]:
    """Ét program i rummet. Alt, det har startet, er væk, når der svares."""
    room, uid = Path(ask["room"]), _owner_of(ask["room"])
    closed = _closed(ask["closed"])
    for p in closed:
        _deny(p)
    _sealed(uid, closed)
    for other in ROOT.glob("*/*"):  # også rum fra en ældre udgave, som ikke er brugt siden
        try:
            _owner_of(str(other))
        except (RumFejl, OSError):  # er ved at blive lavet eller slettet
            pass
    rooms.ROOT = ROOT
    rooms._adopt()
    feed, me = bool(ask.get("feed")), os.getpid()
    env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "TERM": "dumb", "USER": pwd.getpwuid(uid).pw_name, "HOME": str(room / "hjem"),
           "TMPDIR": str(room / "tmp"), "TZ": ask.get("tz") or "", "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0"}

    def lock() -> None:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (rooms.FILE_MAX, rooms.FILE_MAX))
        resource.setrlimit(resource.RLIMIT_NPROC, (rooms.PROCESSES, rooms.PROCESSES))
        os.nice(10)
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("800")
        _become(uid)
        rooms._libc.prctl(1, signal.SIGKILL, 0, 0, 0)  # dør vagten, dør programmet
        if os.getppid() != me:
            os._exit(1)
        _no_net()
        os.umask(0o022)
        here = os.open(room / ask["cwd"], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # som gæsten, og aldrig gennem en genvej
        os.fchdir(here)
        os.close(here)

    proc = subprocess.Popen(ask["argv"], env=env, stdin=0 if feed else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=lock)
    head, tail, most, why = bytearray(), bytearray(), ask["max"], ""
    out, end, look = proc.stdout.fileno(), time.monotonic() + ask["wait"], 0.0
    os.set_blocking(out, False)

    def take() -> bool:
        try:
            chunk = os.read(out, 1 << 16)
        except BlockingIOError:
            return False
        room_left = most * 2 // 3 - len(head)
        head.extend(chunk[:max(0, room_left)])
        tail.extend(chunk[max(0, room_left):])
        if len(tail) > most:
            ask["cut"] = True
            del tail[:-(most // 3)]
        return bool(chunk)

    try:
        while proc.poll() is None and not why:
            ready = select.select([out] + ([] if feed else [0]), [], [], 0.2)[0]
            if out in ready and not take():
                time.sleep(0.05)  # programmet har lukket sin udskrift, men kører endnu
            if 0 in ready and not os.read(0, 4096):
                why = "stoppet"
            if time.monotonic() > look:
                look = time.monotonic() + 1
                rooms._reap(proc.pid)
                why = why or rooms._too_much(rooms._below(me), MEMORY)
            if time.monotonic() > end:
                why = why or f"det tog mere end {ask['wait']} sekunder"
        while take():
            pass
        code = proc.poll()
    finally:
        _clear(uid)
    if len(tail) > most // 3:
        ask["cut"] = True
        del tail[:-(most // 3)]
    text = bytes(head) + (b"\n[...]\n" if ask.get("cut") else b"") + bytes(tail)
    return {"code": code, "why": why, "cut": bool(ask.get("cut")), "out": text.decode("utf-8", "replace")}


def vagt() -> None:
    line = bytearray()
    while not line.endswith(b"\n"):  # ét tegn ad gangen, for resten kan være til programmet
        if not (c := os.read(0, 1)):
            os._exit(1)
        line += c
    ask = json.loads(line)
    try:
        said = {"make": _make, "wipe": _wipe, "stop": _stop, "run": _run}[ask["do"]](ask)
    except RumFejl as exc:
        said = {"error": str(exc)}
    except Exception as exc:
        said = {"error": f"Rummet kunne ikke bruges: {type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(said))


# --- Hubben ---

def _ask(do: str, feed: Callable[[Any], None] | None = None, **more: Any) -> dict[str, Any]:
    sudo = [] if os.getuid() == 0 else ["sudo", "-n"]
    ask = {"do": do, "closed": [str(DATA_DIR), str(Path.home())], "tz": os.environ.get("TZ", ""), "feed": bool(feed), **more}
    try:
        proc = subprocess.Popen([*sudo, sys.executable, "-B", "-c", _START + "vagt()", _APP], cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        raise RumFejl(NO_ROOM) from None
    drain = threading.Thread(target=lambda: ask.update(err=proc.stderr.read()), daemon=True)
    drain.start()
    failed: BaseException | None = None
    try:
        proc.stdin.write(json.dumps(ask).encode() + b"\n")
        proc.stdin.flush()
        if feed:
            feed(proc.stdin)
            proc.stdin.close()
    except BrokenPipeError:
        pass  # vagten siger selv hvorfor
    except BaseException as exc:
        failed = exc
        proc.stdin.close()
    raw = proc.stdout.read()
    proc.wait()
    drain.join(5)
    try:
        proc.stdin.close()
    except OSError:
        pass
    if failed:
        raise failed
    try:
        said = json.loads(raw)
    except ValueError:
        print(f"[AI-CLI-Hub] Lukket rum: {str(ask.get('err', b''))[-300:]}", flush=True)
        raise RumFejl(NO_ROOM) from None
    if said.get("error"):
        raise RumFejl(said["error"])
    return said


NO_ROOM = "Hubben kan ikke lave lukkede rum på denne server"


def can() -> str:
    """Tom, når serveren kan lave et lukket rum. Ellers hvorfor ikke. Laver ikke noget om."""
    if os.uname().machine not in _ARCH or not os.path.exists("/usr/bin/python3"):
        return NO_ROOM
    if os.getuid():
        try:
            if subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode:
                return NO_ROOM
        except (OSError, subprocess.SubprocessError):
            return NO_ROOM
    return ""


def folder(gid: str) -> Path:
    return ROOT / MINE / gid


def left_behind() -> list[str]:
    """Gæster, der stadig har et rum hos denne hub."""
    try:
        return [d.name for d in (ROOT / MINE).iterdir()]
    except OSError:
        return []


def run(gid: str, argv: list[str], wait: int = WAIT, most: int = OUT, cwd: str = "projekt", feed: Callable[[Any], None] | None = None) -> dict[str, Any]:
    return _ask("run", feed, room=str(folder(gid)), argv=argv, wait=wait, max=most, cwd=cwd)


def _hidden(name: str) -> bool:
    from app import changes

    return name in SKIP or (name.startswith(".") and not changes._PLAIN_HIDDEN.fullmatch(name)) or bool(_SECRET.search(name))


def _project_files(top: Path) -> list[tuple[str, os.stat_result]]:
    """Det, der kommer med ind. Genveje følges ikke, så intet uden for mappen kan snige sig med."""
    found, size = [], 0

    def broken(exc: OSError) -> None:
        if exc.filename == str(top):
            raise RumFejl("Mappen kan ikke læses")

    for here, dirs, files in os.walk(top, onerror=broken):
        dirs[:] = sorted(d for d in dirs if not _hidden(d))
        for name in sorted(files):
            path = os.path.join(here, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if _hidden(name) or not (st.st_mode & 0o170000) == 0o100000 or st.st_size > FILE_MAX:
                continue
            found.append((os.path.relpath(path, top), st))
            size += st.st_size
            if len(found) > FILES_MAX or size > SIZE_MAX:
                raise RumFejl(f"Mappen er for stor til en kopi. Vælg en med højst {FILES_MAX} filer og {SIZE_MAX >> 20} MB")
    return found


def _save(gid: str, data: dict[str, Any]) -> None:
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = STORE / f".{gid}.{os.getpid()}-{threading.get_ident()}"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f)
    tmp.replace(STORE / f"{gid}.json")


def _load(gid: str) -> dict[str, Any]:
    try:
        return json.loads((STORE / f"{gid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def project(gid: str) -> str:
    return _load(gid).get("project") or ""


def kept(gid: str) -> bool:
    """Er der ændringer fra en gæst, der er gået?"""
    return bool(_load(gid).get("new")) if (STORE / f"{gid}.json").exists() else False


def _tar(files: list[tuple[str, os.stat_result]], top: Path, base: dict[str, str]) -> Callable[[Any], None]:
    def feed(pipe: Any) -> None:
        with tarfile.open(fileobj=pipe, mode="w|") as tar:
            for rel, st in files:
                try:
                    with open(os.open(top / rel, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                        data = f.read(FILE_MAX)
                except OSError:
                    continue
                info = tarfile.TarInfo(rel)
                info.size, info.mtime, info.mode = len(data), int(st.st_mtime), 0o755 if st.st_mode & 0o100 else 0o644
                tar.addfile(info, io.BytesIO(data))
                base[rel] = hashlib.sha256(data).hexdigest()
    return feed


def make(gid: str, project: str) -> None:
    """Rummet med en kopi af projektet. Går noget galt, er der intet tilbage."""
    top = Path(project).resolve()
    files = _project_files(top)
    if folder(gid).exists():
        _ask("wipe", room=str(folder(gid)))
    _ask("make", hub=MINE, gid=gid)
    base: dict[str, str] = {}
    try:
        got = run(gid, ["tar", "-x", "--no-same-owner", "-f", "-"], WAIT_MAX, feed=_tar(files, top, base))
        if got["why"] or got["code"]:
            raise RumFejl(f"Projektet kunne ikke kopieres: {got['why'] or got['out'][-200:]}")
        _save(gid, {"project": str(top), "base": base, "at": int(time.time())})
    except BaseException:
        _ask("wipe", room=str(folder(gid)))
        raise


def bring(gid: str, files: list[str]) -> None:
    """Gæstens egne vedhæftede filer lægges ind i rummet."""
    todo = [Path(f) for f in files]
    if todo:
        found = [(p.name, p.stat()) for p in todo if p.is_file()]
        for parent in {p.parent for p in todo}:
            run(gid, ["tar", "-x", "--no-same-owner", "-f", "-"], cwd="vedhaeftet", feed=_tar([f for f in found if (parent / f[0]) in todo], parent, {}))


# Kører inde i rummet og fortæller, hvad der er anderledes end ved starten.
_LOOK = """
import base64,hashlib,json,os,sys
ask=json.load(sys.stdin); base=ask["base"]; new={}; seen=set(); room=ask["room"]; n=0
for here,dirs,files in os.walk("."):
    dirs[:]=[d for d in dirs if d not in ask["skip"]]
    for name in files:
        path=os.path.relpath(os.path.join(here,name),"."); n+=1
        if n>60000: break
        try:
            if os.path.islink(path) or not os.path.isfile(path): continue
            path.encode(); size=os.path.getsize(path)
            with open(path,"rb") as f: data=f.read(ask["file"])
        except (OSError,ValueError): continue
        seen.add(path)
        if hashlib.sha256(data).hexdigest()==base.get(path): continue
        keep=size<=ask["show"] and size*4//3<=room
        if keep: room-=size*4//3
        new[path]=base64.b64encode(data).decode() if keep else None
json.dump({"new":new,"gone":[p for p in base if p not in seen]},sys.stdout)
"""


def _in_room(gid: str) -> dict[str, Any]:
    """{sti: indholdet, None = slettet, False = for stor}. Svaret kommer fra rummet, så intet i det tages for givet."""
    base = _load(gid).get("base") or {}
    ask = json.dumps({"base": base, "skip": sorted(SKIP | {".git", ".venv"}), "file": FILE_MAX, "show": SHOW_MAX, "room": FETCH_MAX}).encode()
    got = run(gid, ["/usr/bin/python3", "-I", "-c", _LOOK], WAIT_MAX, FETCH_MAX * 3, feed=lambda pipe: pipe.write(ask) and None)
    if got["why"] or got["code"] or got["cut"]:
        raise RumFejl("Ændringerne i rummet kunne ikke læses")
    said, out = json.loads(got["out"]), {}
    for rel, raw in said["new"].items():
        parts = Path(rel).parts
        if not parts or rel.startswith("/") or ".." in parts or "\0" in rel or any(_hidden(p) for p in parts):
            continue
        out[rel] = False if raw is None else base64.b64decode(raw)
    return {**out, **{rel: None for rel in said["gone"] if rel in base}}


_seen: dict[str, tuple[float, dict[str, Any]]] = {}


def changed(gid: str, fresh: bool = True) -> dict[str, Any]:
    """Det, gæsten har ændret. Er rummet væk, er det det, der blev gemt, da gæsten gik."""
    if folder(gid).exists():
        hit = _seen.get(gid)  # én læsning: en anden tråd kan tømme cachen midt i
        if fresh or hit is None or time.monotonic() - hit[0] > 60:
            hit = (time.monotonic(), _in_room(gid))
            _seen.clear()
            _seen[gid] = hit
        return hit[1]
    data = _load(gid)
    return {rel: base64.b64decode(v) if isinstance(v, str) else v for rel, v in (data.get("new") or {}).items()}


SHORTCUT = "Stien går gennem en genvej i dit projekt, så filen kan ikke hentes ind."


def _folders(project: str, rel: str) -> None:
    """Laver de mapper, filen mangler, én ad gangen og aldrig gennem en genvej."""
    here = os.open(project, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in Path(rel).parts[:-1]:
            try:
                os.mkdir(part, dir_fd=here)
            except FileExistsError:
                pass
            above, here = here, os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=here)
            os.close(above)
    except OSError as exc:
        raise RumFejl(SHORTCUT if exc.errno in (errno.ELOOP, errno.ENOTDIR) else f"Mappen kunne ikke laves: {exc.strerror}") from None
    finally:
        os.close(here)


def entry(gid: str, rel: str, now: dict[str, Any]) -> dict[str, Any]:
    """Filens ændring, som changes.py kender den, og om den kan hentes ind: ("ja" | "gjort" | "nej", hvorfor)."""
    from app import changes

    data = _load(gid)
    path = os.path.join(data.get("project") or "/", rel)
    edit: dict[str, Any] = {"p": path, "k": "update"}
    out = {"path": path, "edits": [edit], "why": "", "state": "nej", "reason": ""}
    if rel not in now:
        return {**out, "why": "Filen er hentet ind i dit projekt.", "state": "gjort", "reason": "Filen er hentet ind i dit projekt."}
    try:
        file = changes.allowed(path, data["project"])
        if not file:
            raise changes.Unreadable(changes.refusal(path))
        if str(file) != path:  # projektets egen sti er uden genveje, så her er der en længere inde
            raise changes.Unreadable(SHORTCUT)
        mine = changes.read(file)
        if now[rel] is False:
            raise changes.Unreadable(changes.BIG)
        theirs = None if now[rel] is None else changes.text_of(now[rel])
    except changes.Unreadable as exc:
        return {**out, "why": str(exc), "reason": str(exc)}
    edit.update(k="add" if mine is None else "delete" if theirs is None else "update", before=mine, after=theirs)
    if mine == theirs:
        out.update(state="gjort", reason="Filen er den samme i dit projekt.")
    elif (hashlib.sha256(mine.encode()).hexdigest() if mine is not None else None) == data["base"].get(rel):
        out["state"] = "ja"
    else:
        out["reason"] = "Filen er også blevet ændret i dit projekt, så den kan ikke hentes ind uden at miste det."
    return out


def fetch(gid: str, rel: str, seen: str) -> None:
    """Lægger én fil ind i ejerens projekt, hvis den er, som ejeren så den, og ejerens egen ikke er ændret siden kopien."""
    from app import changes

    got = entry(gid, rel, changed(gid))
    if got["state"] != "ja":
        raise RumFejl(got["reason"])
    edit, data = got["edits"][0], _load(gid)
    if changes.mark(edit["after"]) != seen:
        raise RumFejl("Gæsten har ændret filen igen. Luk visningen, og åbn den igen.")
    if edit["before"] is None:
        _folders(data["project"], rel)
    try:  # det samme som at fortryde, bare den anden vej
        changes.undo(got["path"], {"edits": [{"p": got["path"], "k": "update", "before": edit["after"], "after": edit["before"]}], "why": ""}, data["project"], changes.mark(edit["before"]), exact=True)
    except ValueError as exc:
        raise RumFejl(str(exc)) from None
    data = _load(gid)
    if edit["after"] is None:
        data["base"].pop(rel, None)
    else:
        data["base"][rel] = hashlib.sha256(edit["after"].encode()).hexdigest()
    (data.get("new") or {}).pop(rel, None)
    _save(gid, data)
    _seen.clear()


def end(gid: str) -> None:
    """Stopper alt i rummet, gemmer gæstens ændringer til ejeren og sletter rummet."""
    if not folder(gid).exists():
        return
    try:
        _ask("stop", room=str(folder(gid)))
        _save(gid, {**_load(gid), "new": {rel: base64.b64encode(v).decode() if isinstance(v, bytes) else v for rel, v in _in_room(gid).items()}, "ended": int(time.time())})
    except (RumFejl, ValueError, KeyError, OSError) as exc:
        print(f"[AI-CLI-Hub] Gæstens ændringer kunne ikke gemmes: {exc}", flush=True)
    _seen.clear()
    _ask("wipe", room=str(folder(gid)))
    for old in STORE.glob("*.json"):
        if time.time() - old.stat().st_mtime > KEEP and not (ROOT / MINE / old.stem).exists():
            old.unlink(missing_ok=True)


# --- Værktøjerne, Claude får ---

# Kører inde i rummet, som gæstens bruger.
_FILE = """
import json,os,sys
a=json.load(sys.stdin)
try:
    p=os.path.expanduser(a["file_path"])
    if a["do"]=="Write":
        os.makedirs(os.path.dirname(os.path.abspath(p)),exist_ok=True)
        open(p,"w",encoding="utf-8",newline="").write(a["content"]); print("Filen er gemt")
    else:
        with open(p,encoding="utf-8",newline="",errors="replace" if a["do"]=="Read" else "strict") as f: t=f.read(20000000)
        if a["do"]=="Read":
            at=max(1,int(a.get("offset") or 1)); rows=t.split("\\n"); some=rows[at-1:at-1+int(a.get("limit") or 1500)]
            print("\\n".join(f"{i}\\t{r[:2000]}" for i,r in enumerate(some,at)))
            if at-1+len(some)<len(rows): print(f"[{len(rows)} linjer i alt]")
        else:
            n=t.count(a["old_string"]) if a["old_string"] else 0
            if not n: sys.exit("Teksten findes ikke i filen")
            if n>1 and not a.get("replace_all"): sys.exit(f"Teksten findes {n} steder. Tag mere med, eller brug replace_all")
            open(p,"w",encoding="utf-8",newline="").write(t.replace(a["old_string"],a["new_string"])); print("Filen er rettet")
except (OSError,ValueError) as e: sys.exit(f"Fejl: {e}")
"""


def _schema(need: list[str], **props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": {k: {"type": t, "description": d} for k, (t, d) in props.items()}, "required": need}


_PATH = ("string", "Stien. Uden / foran regnes den fra projektets mappe")
TOOLS = [
    {"name": "Bash", "description": f"Kører en kommando i projektets mappe. Den stoppes efter {WAIT} sekunder, medmindre timeout siger andet. Der er intet net, og alt, kommandoen har startet, stopper, når den er færdig.",
     "inputSchema": _schema(["command"], command=("string", "Kommandoen"), description=("string", "Kort, hvad den gør"), timeout=("integer", f"Sekunder, højst {WAIT_MAX}"))},
    {"name": "Read", "description": "Læser en tekstfil med linjenumre.", "inputSchema": _schema(["file_path"], file_path=_PATH, offset=("integer", "Første linje"), limit=("integer", "Antal linjer"))},
    {"name": "Write", "description": "Skriver hele filen forfra.", "inputSchema": _schema(["file_path", "content"], file_path=_PATH, content=("string", "Hele indholdet"))},
    {"name": "Edit", "description": "Bytter en tekst i en fil ud med en anden. Teksten skal passe præcist.",
     "inputSchema": _schema(["file_path", "old_string", "new_string"], file_path=_PATH, old_string=("string", "Det, der står nu"), new_string=("string", "Det, der skal stå"), replace_all=("boolean", "Alle steder"))},
]


def _alive(gid: str) -> bool:
    """Læses fra listen hver gang, så en gæst, der er smidt ud, ikke kan mere."""
    try:
        found = json.loads((DATA_DIR / "guests.json").read_text(encoding="utf-8"))["guests"]
    except (OSError, ValueError, KeyError):
        return False
    return any(g.get("id") == gid and g.get("status") == "active" and g.get("expires", 0) > time.time() and g.get("room") for g in found)


def _call(gid: str, name: str, given: dict[str, Any]) -> tuple[str, bool]:
    if not _alive(gid):
        return "Gæstens adgang er slut", True
    try:
        if name == "Bash":
            wait = min(WAIT_MAX, max(1, int(given.get("timeout") or WAIT)))
            got = run(gid, ["/bin/bash", "-c", str(given["command"])], wait)
        elif name in ("Read", "Write", "Edit"):
            ask = json.dumps({**given, "do": name}).encode()
            got = run(gid, ["/usr/bin/python3", "-I", "-c", _FILE], 60, OUT * 3, feed=lambda pipe: pipe.write(ask) and None)
        else:
            return "Værktøjet findes ikke", True
    except (RumFejl, KeyError, TypeError, ValueError) as exc:
        return f"Fejl: {exc}", True
    text = got["out"].rstrip("\n")
    if got["why"]:
        text += f"\n[Stoppet: {got['why']}]"
    elif got["code"]:
        text += f"\n[Sluttede med kode {got['code']}]"
    return text.strip("\n") or "(ingen udskrift)", bool(got["why"] or got["code"])


def vaerktoejer() -> None:
    """MCP over stdin og stdout. Lukker Claude, eller er gæstens tid gået, lukker vi, og så stopper vagten det, der kører."""
    gid, lock = sys.argv[2], threading.Lock()

    def answer(mid: Any, **what: Any) -> None:
        with lock:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, **what}) + "\n")
            sys.stdout.flush()

    def call(mid: Any, params: dict[str, Any]) -> None:
        text, bad = _call(gid, str(params.get("name")), params.get("arguments") or {})
        answer(mid, result={"content": [{"type": "text", "text": text}], "isError": bad})

    def watch() -> None:
        while _alive(gid):
            time.sleep(2)
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            continue
        if method == "initialize":
            answer(mid, result={"protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "rum", "version": "1"}})
        elif method == "tools/list":
            answer(mid, result={"tools": TOOLS})
        elif method == "tools/call":
            threading.Thread(target=call, args=(mid, params), daemon=True).start()
        elif method == "ping":
            answer(mid, result={})
        else:
            answer(mid, error={"code": -32601, "message": "Kendes ikke"})
    os._exit(0)


def flags(gid: str) -> list[str]:
    """Det, Claude startes med, for at få værktøjerne. Kun dem: ejerens egne indstillinger og værktøjer er slået fra."""
    server = {"command": sys.executable, "args": ["-B", "-c", _START + "vaerktoejer()", _APP, gid], "env": {"AI_HUB_DATA_DIR": str(DATA_DIR)}}
    return ["--mcp-config", json.dumps({"mcpServers": {"rum": server}})]


def prompt(gid: str, name: str) -> str:
    return (
        f"Du arbejder i en kopi af projektet {name} i et lukket rum. Mappen er {folder(gid) / 'projekt'}. Brug værktøjerne Bash, Read, Write og Edit fra rum til filer og kommandoer. "
        f"Filer, brugeren vedhæfter, ligger i {folder(gid) / 'vedhaeftet'}. "
        "Rummet har intet net, så pakker kan ikke hentes, og en lokal server kan ikke prøves. /proc er lukket, så ps, /dev/stdout og <(...) virker ikke. Terminaler (pty, script) og System V-IPC er også lukket. Skjulte filer og filer med nøgler er ikke med i kopien. Du kan ikke nå resten af serveren, og det er med vilje. "
        "Hubbens ejer ser dine ændringer og henter selv dem ind, der skal bruges, så sig aldrig, at noget er lagt ind i det rigtige projekt. "
    )
