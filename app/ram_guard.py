"""Passer på, at hubben ikke bruger al hukommelsen på serveren.

Hvert sekund ses der efter, hvor meget der er brugt, hvor meget serveren har fri, og hvor hurtigt det går. Der er tre trin:
ryd op, begynd ikke på nyt, og stop det, der fylder mest og betyder mindst. Vokser et program så hurtigt, at serveren er tør
om et øjeblik, stoppes det med det samme, uanset trinnet. Et svar, en testmaskine og hubben selv stoppes aldrig.

Kun den udgave, der er i brug, griber ind. De andre udgaver og agenternes kommandoer læser, hvordan det står, i filen SHARED.
Filen bruger kun Pythons eget bibliotek, for prøverummene og testmaskinernes kommandoer bruger den også.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
SHARED = Path(os.environ.get("AI_HUB_RUN_DIR", "/run/ai-hub")) / "hukommelse.json"
LOG = DATA_DIR / "hukommelse.json"
GROUP = Path("/sys/fs/cgroup")
ARC = Path("/proc/spl/kstat/zfs/arcstats")
ROOMS = os.environ.get("AI_HUB_ROOMS_DIR", "/tmp/proeverum") + "/"
GB = 2 ** 30
STEP_S = 1.0
ENTER, LEAVE = (70, 85, 95), (60, 78, 88)  # procent af grænsen, hvor hvert trin begynder og slutter
FREE_ENTER, FREE_LEAVE = (2.0, 1.5, 1.0), (2.4, 1.8, 1.25)  # det samme for det, serveren har fri, målt i reserver
SOON_S = 25  # er der mindre end det til, at serveren er tør, stoppes det, der vokser
AGENT, TOOL = 300, 500  # hvor gerne kernen må tage dem, hvis den selv må lukke noget. Hubben har 0, prøverum og testmaskiner 800
MARK = "AI_HUB_AGENT"  # i miljøet hos alt, en agent starter. Så kan det kendes, også når det har løsrevet sig
AGENTS = {"claude", "codex", "agy", "gemini", "grok"}
RUNNERS = {"node", "bun", "bash", "sh"}
supervised = False  # serve.py sætter den. En hub, der bare prøves, må ikke røre de fælles prøverum og den fælles fil


def _libc(name: str) -> Any:
    """En funktion i systemets bibliotek. Den findes ikke alle steder, og så gøres der ikke noget."""
    try:
        return getattr(ctypes.CDLL(None), name)
    except (OSError, AttributeError):
        return None


def few_arenas() -> None:
    """Uden det her beholder hver tråd sin egen bunke brugt hukommelse, ca. 60 MB. Skal kaldes, før der er tråde."""
    if call := _libc("mallopt"):
        call(-8, 2)  # M_ARENA_MAX


def trim() -> None:
    if call := _libc("malloc_trim"):
        call(0)


# --- Hvad er der, og hvad er der brugt ---

@dataclass
class Room:
    """GB."""
    limit: float
    used: float
    total: float  # hele serveren
    free: float  # det, serveren har fri til alle
    fixed: bool = True  # grænsen er valgt af nogen, ikke gættet af hubben

    @property
    def reserve(self) -> float:
        return reserve(self.total)

    @property
    def left(self) -> float:
        return min(self.limit - self.used if self.fixed else float("inf"), self.free - self.reserve)

    @property
    def percent(self) -> float:
        return 100 * self.used / self.limit


def reserve(total: float) -> float:
    """Så meget skal der altid være til resten af serveren. En lille server kan ikke undvære 2 GB, og en stor har nok i 6."""
    return min(max(2.0, total * 0.08), 6.0, total * 0.15)


def guess(total: float, free: float, used: float) -> float:
    """Grænsen, når ingen har valgt en: 20 GB på en stor server, 8 på en med 32, og mindre, når de andre allerede har taget det."""
    low = max(min(4.0, total / 2), min(used * 1.5, used + free - reserve(total)))  # hubben må ikke være over fra første færd
    return float(round(max(low, min(20.0, total * 0.4 - 4.8, used + free - reserve(total)))))


def _number(path: Path) -> float | None:
    try:
        return int(path.read_text()) / GB
    except (OSError, ValueError):  # filen er der ikke, eller der står "max"
        return None


def chosen() -> float | None:
    """Den grænse, nogen har sat: på containeren eller med AI_HUB_MEMORY_GB."""
    if (hard := _number(GROUP / "memory.max")) is not None:
        return hard
    try:
        own = float(os.environ.get("AI_HUB_MEMORY_GB", "").replace(",", "."))
        return own if 0.5 <= own < 1e6 else None
    except ValueError:
        return None


def server() -> tuple[float, float]:
    rows = dict(re.findall(r"^(MemTotal|MemAvailable):\s+(\d+)", Path("/proc/meminfo").read_text(), re.M))
    total, free = int(rows["MemTotal"]) / 2 ** 20, int(rows["MemAvailable"]) / 2 ** 20
    try:  # ZFS' egen kopi af filer bliver også givet fri, men ikke på et øjeblik, så det hele regnes ikke med
        zfs = dict(re.findall(r"^(size|c_min)\s+\d+\s+(\d+)", ARC.read_text(), re.M))
        free += 0.7 * max(0, int(zfs["size"]) - int(zfs["c_min"])) / GB
    except (OSError, ValueError, KeyError):
        pass
    return total, min(free, total)


def in_use() -> float | None:
    """Det, containeren reelt bruger. Filer, Linux kun holder på for fart, bliver givet fri, når der er brug for det."""
    if (now := _number(GROUP / "memory.current")) is None:
        return None
    try:
        rows = re.findall(r"^(?:(?:in)?active_file|slab_reclaimable) (\d+)", (GROUP / "memory.stat").read_text(), re.M)
    except OSError:
        rows = []
    return max(0.0, now - sum(map(int, rows)) / GB)


# --- Programmerne ---

@dataclass
class Proc:
    pid: int
    parent: int
    born: str
    mem: float  # GB. Et hurtigt skøn, til exact() har regnet efter
    words: list[str]
    kind: str = "hub"  # hub, agent, tool, machine, room
    chat: str = ""
    room: str = ""  # prøverummets mappe
    own: bool = False
    keeper: bool = False
    agents: bool = False  # mærket fra en agent
    whole: float = 0.0  # med det, den deler med andre

    @property
    def id(self) -> tuple[int, str]:
        return self.pid, self.born


@dataclass
class Unit:
    """Én kommando, en agent har startet, med alt det, den selv har startet. Eller et prøverum."""
    key: tuple[int, str]
    kind: str  # tool, room
    procs: list[Proc]
    chat: str = ""
    agent: tuple[int, str] | None = None
    rate: float = 0.0  # GB i sekundet
    born: float | None = None

    @property
    def who(self) -> Any:
        return self.chat or self.agent or self.key

    @property
    def mem(self) -> float:
        return sum(p.mem for p in self.procs)

    @property
    def name(self) -> str:
        if self.kind == "room":
            return Path(self.procs[0].room).name
        return _title(max(self.procs, key=lambda p: p.mem).words)


def _title(words: list[str]) -> str:
    """Hvad brugeren ville kalde programmet. Aldrig hele kommandoen, for der kan stå hemmeligheder i den."""
    first = os.path.basename(words[0]) if words and words[0] else "program"
    script = os.path.basename(words[1]) if len(words) > 1 else ""
    known = re.match(r"python|node|bun|ruby|perl|java|(ba|z)?sh$", first)
    return (f"{first} {script}" if known and re.fullmatch(r"[\w.-]+\.\w{1,5}", script) and script[0] != "-" else first)[:60]


def _is_agent(words: list[str]) -> bool:
    first = words[0] if words else ""
    name = os.path.basename(first)
    if name in AGENTS or "/claude/versions/" in first:
        return True
    script = next((w for w in words[1:3] if not w.startswith("-")), "")
    return (name in RUNNERS or name.startswith("python")) and os.path.basename(script) in AGENTS


_page = os.sysconf("SC_PAGE_SIZE") / GB
_tick = os.sysconf("SC_CLK_TCK")
_known: dict[tuple[int, str, str], Proc] = {}


def _look(pid: int, born: str) -> Proc:
    """Det, der ikke ændrer sig, så længe programmet er det samme."""
    proc = Proc(pid, 0, born, 0.0, [])
    try:
        proc.words = [w.decode("utf-8", "replace") for w in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:6]]
        env = dict(e.split(b"=", 1) for e in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0") if b"=" in e)
    except OSError:  # væk, eller startet af en anden bruger
        env = {}
    proc.chat = os.fsdecode(env.get(b"AI_HUB_CHAT", b""))
    proc.agents = MARK.encode() in env or b"CLAUDECODE" in env
    proc.own = env.get(b"AI_HUB_DATA_DIR") == os.fsencode(str(DATA_DIR))
    mark = os.fsdecode(env.get(b"AI_HUB_PROEVERUM", b""))
    if mark.startswith(ROOMS) and mark != os.environ.get("AI_HUB_PROEVERUM"):
        proc.room = mark
    name = os.path.basename(proc.words[0]) if proc.words else ""
    proc.keeper = "app.rooms" in proc.words and "_vogt" in proc.words
    if name.startswith("qemu-system"):
        proc.kind = "machine"
    elif proc.room or proc.keeper:
        proc.kind = "room"
    elif _is_agent(proc.words):
        proc.kind = "agent"
    return proc


def scan() -> dict[int, Proc]:
    """Alle programmer i containeren. Tager 1-5 tusindedele af et sekund."""
    global _known
    found, seen = {}, {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            head, _, tail = Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")
            mem = Path(f"/proc/{pid}/statm").read_text().split()
            got = tail.split()
            if got[0] == "Z":
                continue
            born, parent, all_, shared = got[19], int(got[1]), int(mem[1]), int(mem[2])
        except (OSError, ValueError, IndexError):  # ét program må aldrig stå i vejen for resten
            continue
        key = (int(pid), born, head)  # navnet er med, for et program kan skifte sig selv ud med et andet
        fixed = _known.get(key) or _look(key[0], born)
        if fixed.words and fixed.words[0]:  # ellers er den lige født, og næste gang læses den igen
            seen[key] = fixed
        found[key[0]] = replace(fixed, parent=parent, mem=max(0, all_ - shared) * _page, whole=all_ * _page)
    _known = seen
    _family(found)
    return found


def _family(procs: dict[int, Proc]) -> None:
    """Hvad der hører til hubben, og hvad der er startet af en agent, går i arv."""
    me = os.getpid()

    def above(p: Proc) -> list[Proc]:
        line = []
        while (p := procs.get(p.parent)) and p.pid != 1 and p not in line:
            line.append(p)
        return line

    for p in procs.values():
        line = above(p)
        p.own = p.own or p.pid == me or any(x.pid == me or x.own for x in line)
    for p in procs.values():
        if p.kind != "hub" or p.pid in (me, os.getppid(), 1):
            continue
        name = os.path.basename(p.words[0]) if p.words else ""
        if "app.serve" in p.words or name.startswith(("tmux", "tailscaled")) or any(w.endswith("/supervisor.py") for w in p.words):
            continue
        line = above(p)
        first = next((x for x in line if x.kind in ("agent", "machine", "room") or x.pid == me or "app.serve" in x.words), None)
        if first and first.kind == "agent" or first is None and (p.chat or p.agents or p.id in _seen or any(x.id in _seen for x in line)) and not any((x.words or [""])[0].startswith("tmux") for x in line):
            p.kind = "tool"
    # Løsriver den sig senere, er forælderen væk. Så huskes det.
    _seen.intersection_update(p.id for p in procs.values())
    _seen.update(p.id for p in procs.values() if p.kind == "tool")


_seen: set[tuple[int, str]] = set()
_exact: dict[tuple[int, str], tuple[float, float, float]] = {}


def exact(p: Proc, old_s: float = 0.0) -> float:
    """GB, hvor det, flere programmer deler, kun tæller én gang, og delt hukommelse er med. Er 10 gange langsommere end scan().
    `old_s`: så gammelt må tallet være, hvis programmet ikke har ændret sig."""
    now = time.monotonic()
    if (hit := _exact.get(p.id)) and now - hit[0] < old_s and abs(hit[1] - p.whole) < 0.01 + 0.05 * hit[1]:
        return hit[2]
    try:
        rows = re.findall(r"^Pss_(?:Anon|Shmem):\s+(\d+)", Path(f"/proc/{p.pid}/smaps_rollup").read_text(), re.M)
        got = sum(map(int, rows)) / 2 ** 20 if rows else p.mem
    except (OSError, ValueError):  # væk, eller startet af en anden bruger
        got = p.mem
    if len(_exact) > 2000:
        _exact.clear()
    _exact[p.id] = (now, p.whole, got)
    return got


def units(procs: dict[int, Proc]) -> list[Unit]:
    found: dict[Any, Unit] = {}
    for p in procs.values():
        if p.kind == "room":
            if p.room:
                found.setdefault(p.room, Unit((0, p.room), "room", [])).procs.append(p)
        elif p.kind == "tool" and p.own:
            top = p
            while (up := procs.get(top.parent)) and up.kind == "tool":
                top = up
            agent = procs.get(top.parent)
            unit = found.setdefault(top.id, Unit(top.id, "tool", [], top.chat, agent.id if agent and agent.kind == "agent" else None))
            unit.procs.append(p)
    return list(found.values())


# --- Hvad skal der gøres. Rene regnestykker, så de kan prøves ---

def stage(now: int, room: Room) -> int:
    """Trinnet 0-3. Det tager mere at komme op på et trin end at blive der, så det ikke skifter frem og tilbage."""
    def reached(i: int, percent: tuple[int, ...], free: tuple[float, ...]) -> bool:
        # En grænse, hubben selv har gættet, er kun en grund til at rydde op. Resten afgøres af, hvad serveren har fri.
        return room.percent >= percent[i] and (room.fixed or i == 0) or room.free < free[i] * room.reserve

    up = max((i + 1 for i in range(3) if reached(i, ENTER, FREE_ENTER)), default=0)
    stay = max((i + 1 for i in range(now) if reached(i, LEAVE, FREE_LEAVE)), default=0)
    return max(up, stay)


def slope(points: Any, at: float, value: float, born: float | None = None) -> float:
    """GB i sekundet de seneste sekunder. `born`: programmet begyndte dér og fyldte ingenting."""
    if born is not None and at - born <= 6:
        first = (born, 0.0)
    else:
        first = next(((t, v) for t, v in points if at - t <= 6), (at, value))
    return (value - first[1]) / (at - first[0]) if at - first[0] >= 1 else 0.0


def runs_dry(room: Room, used_rate: float, free_rate: float) -> float:
    """Sekunder til grænsen, eller til serveren kun har sin reserve, hvis det fortsætter sådan her."""
    ways = [(room.limit - room.used if room.fixed else float("inf"), used_rate), (room.free - room.reserve, -free_rate)]
    return min((max(0.0, left) / rate for left, rate in ways if rate > 0.005), default=float("inf"))


def _grouped(some: list[Unit]) -> list[tuple[float, float, list[Unit]]]:
    """Alt fra den samme agent lagt sammen: fart, GB og kommandoerne."""
    by: dict[Any, list[Unit]] = {}
    for u in some:
        by.setdefault(u.who, []).append(u)
    return [(sum(u.rate for u in us), sum(u.mem for u in us), us) for us in by.values()]


def choose(room: Room, used_rate: float, free_rate: float, some: list[Unit]) -> tuple[Unit, str] | None:
    """Det ene, der skal stoppes nu, og hvorfor: "fart" eller "plads". Aldrig hubben, en agent eller en testmaskine, for de er ikke med i listen."""
    size, limit = (lambda u: u.mem), room.limit
    if (dry := runs_dry(room, used_rate, free_rate)) < SOON_S:
        total = max(used_rate, -free_rate)
        growing = [u for u in some if u.rate > 0.005]
        # Det skal være det, der er skyld i det, og have taget mere, end der er tilbage. Ellers rammes et program, der bare er ved at starte.
        guilty = lambda rate, mem: rate >= 0.4 * total and mem > room.left and mem >= 0.05 * limit  # noqa: E731
        fast = max(growing, key=lambda u: u.rate, default=None)
        if fast and guilty(fast.rate, fast.mem):
            return fast, "fart"
        groups = _grouped(growing)
        # Flere små fra den samme agent, og til sidst flere små fra hver sin
        ours = max((g for g in groups if guilty(g[0], g[1])), key=lambda g: g[0], default=None)
        if not ours and dry < 8 and guilty(sum(u.rate for u in growing), sum(map(size, growing))):
            ours = max(groups, key=lambda g: g[0])
        if ours and (best := max(ours[2], key=size)).mem >= 0.01 * limit:
            return best, "fart"
    if not (room.fixed and room.percent >= ENTER[2]) and room.free >= room.reserve:
        return None
    tools = [u for u in some if u.kind == "tool" and u.mem >= 0.025 * limit]
    groups = _grouped(tools)
    for these in (
        [u for u in some if u.kind == "room" and u.mem >= 0.02 * limit],
        [u for rate, mem, us in groups if mem >= 0.1 * limit and rate * 30 >= 0.02 * limit for u in us],
        [u for _rate, mem, us in groups if mem >= 0.25 * limit for u in us],
        [u for u in tools if u.rate * 30 >= 0.005 * limit],
        tools if sum(map(size, tools)) >= 0.5 * limit else [],
    ):
        if these:
            return max(these, key=size), "plads"
    return None


# --- Vagten ---

@dataclass
class Guard:
    """Alt udefra kan skiftes ud i en prøve: målingen, uret og det at stoppe noget."""
    active: Callable[[], bool] = lambda: True
    tidy: Callable[[], None] = lambda: None  # lukker det, der står ledigt
    twice: Callable[[dict[str, Any]], None] = lambda event: None  # siger til brugeren, at det skete igen
    measure: Callable[[dict[int, Proc]], Room] | None = None
    level: int = 0
    room: Room | None = None
    procs: dict[int, Proc] = field(default_factory=dict)
    since: float = 0.0  # hvornår der blev trangt (trin 2)
    limit: float = 0.0
    fixed: bool = False
    points: deque[tuple[float, float, float]] = field(default_factory=lambda: deque(maxlen=12))
    sizes: dict[Any, deque[tuple[float, float]]] = field(default_factory=dict)
    exact: dict[Any, deque[tuple[float, float]]] = field(default_factory=dict)
    raised: set[tuple[int, str, int]] = field(default_factory=set)
    stopped: list[tuple[float, Any]] = field(default_factory=list)
    fast_until: float = -1e9
    room_until: float = -1e9
    closing: dict[Any, float] = field(default_factory=dict)  # stoppet, men måske ikke helt væk endnu
    told: dict[Any, float] = field(default_factory=dict)
    tidied: float = -1e9
    trimmed: tuple[float, float] = (-1e9, 0.0)
    shared: float = -1e9
    warned: float = -1e9
    killed: int | None = None

    def _measure(self, procs: dict[int, Proc]) -> Room:
        total, free = server()
        used = in_use()
        if used is None:  # ikke i en container, vi kan se ind i
            used = sum(exact(p, 10) if p.whole > 0.03 else p.mem for p in procs.values() if p.own or p.kind in ("room", "machine"))
        fixed = chosen()
        if fixed is None and not self.limit:  # gættes kun én gang, så den ikke hopper
            self.limit = guess(total, free, used)
        machines = sum(p.mem for p in procs.values() if p.kind == "machine")
        # Er grænsen kun et gæt, skal en testmaskine, brugeren selv har tændt, ikke gøre alt andet trangt.
        return Room(min(fixed, total) if fixed else min(self.limit + machines, total * 0.8), used, total, free, fixed is not None)

    def round(self, at: float | None = None) -> None:
        at = time.monotonic() if at is None else at
        procs = scan()
        self.room = room = (self.measure or self._measure)(procs)
        self.procs = procs
        used_rate = slope([(t, u) for t, u, _f in self.points], at, room.used)
        free_rate = slope([(t, f) for t, _u, f in self.points], at, room.free)
        self.points.append((at, room.used, room.free))
        self._trim(at, procs)
        if not self.active():  # en ældre udgave gør kun sine svar færdige
            self.level = 0
            return
        self._raise(procs)
        before, self.level = self.level, stage(self.level, room)
        self.since = (self.since or time.time()) if self.level >= 2 else 0.0
        if supervised and (self.level != before or at - self.shared >= 5):
            self.shared = at
            _write(SHARED, {"level": self.level, "at": time.time(), "since": self.since})
        self._by_kernel()
        if self.level >= 1 and at - self.tidied >= 60:
            self.tidied = at
            self.tidy()
        if self.level >= 2 > before and at - self.warned >= 600:
            self.warned = at
            note({"what": "wait"})
        # Først når det spidser til, regnes hvert program ordentligt efter. Det koster mere.
        if self.level == 0 and runs_dry(room, used_rate, free_rate) >= 60:
            self.sizes = {}
            return
        self.closing = {k: t for k, t in self.closing.items() if at - t < 20}
        some = [u for u in units(procs) if u.key not in self.closing and (u.kind == "tool" or supervised)]
        self._grow(at, some, 0.01 * room.limit)
        if at < self.fast_until or not (pick := choose(room, used_rate, free_rate, some)):
            return
        unit, why = pick
        if why == "plads" and at < self.room_until:  # det forrige skal nå at give sin hukommelse tilbage. Løber noget løbsk imens, ventes der ikke
            return
        if why == "fart":
            self.fast_until = at + 3
        else:
            self.room_until = at + 10
        self.closing[unit.key] = at
        self._stop(at, unit, why)

    def _grow(self, at: float, some: list[Unit], small: float) -> None:
        old, self.sizes = self.sizes, {}
        up = time.clock_gettime(time.CLOCK_BOOTTIME)
        for u in some:
            if sum(p.whole for p in u.procs) >= small:  # det er altid det højeste, den kan fylde
                for p in u.procs:
                    p.mem = exact(p)
            points = self.sizes[u.key] = old.get(u.key) or deque(maxlen=12)
            u.born = at - (up - int(u.key[1]) / _tick) if u.kind == "tool" else None
            u.rate = slope(points, at, u.mem, u.born)
            points.append((at, u.mem))

    def _trim(self, at: float, procs: dict[int, Proc]) -> None:
        """Når hubben er vokset, eller efter fem minutter. Så bliver det, et tungt kald brugte, givet tilbage bagefter."""
        mine = procs[os.getpid()].mem if os.getpid() in procs else 0.0
        if at - self.trimmed[0] >= (10 if mine > self.trimmed[1] + 0.05 else 300):
            trim()
            self.trimmed = (at, _own())

    def _raise(self, procs: dict[int, Proc]) -> None:
        """Også dem, der kørte i forvejen. Der hæves kun: et prøverum har mere."""
        now = set()
        for p in procs.values():
            want = {"agent": AGENT, "tool": TOOL}.get(p.kind)
            if not want or not p.own or p.pid == os.getpid():
                continue
            now.add((p.pid, p.born, want))
            if (p.pid, p.born, want) not in self.raised:
                raise_score(p.pid, want)
        self.raised = now

    def _by_kernel(self) -> None:
        try:
            many = int(re.search(r"^oom_kill (\d+)", (GROUP / "memory.events").read_text(), re.M)[1])
        except (OSError, TypeError):
            return
        if self.killed is not None and many > self.killed:
            note({"what": "kernel"})
        self.killed = many

    def _stop(self, at: float, unit: Unit, why: str) -> None:
        who = unit.who
        self.stopped = [(t, w) for t, w in self.stopped if at - t < 1800]
        again = unit.kind == "tool" and any(w == who and unit.born is not None and t < unit.born for t, w in self.stopped)  # startet igen bagefter
        event = {"what": "stop", "kind": unit.kind, "name": unit.name, "gb": round(unit.mem, 1), "why": why, "chat": unit.chat, "again": again}
        if not self.active():  # der kan være skiftet udgave, mens der blev regnet
            return
        if not (end_room if unit.kind == "room" else end_tool)(unit, text(event, agent=True)):
            return
        self.stopped.append((at, who))
        note(event)
        print(f"[AI-CLI-Hub] {text(event)}", flush=True)
        if again and at - self.told.get(who, -1e9) >= 1800:
            self.told[who] = at
            self.twice(event)


def _own() -> float:
    try:
        got = Path("/proc/self/statm").read_text().split()
        return (int(got[1]) - int(got[2])) * _page
    except OSError:
        return 0.0


def _parts(procs: dict[int, Proc], used: float) -> dict[str, float]:
    parts = {k: sum(exact(p, 10) if p.whole > 0.05 else p.mem for p in procs.values() if p.kind == k) for k in ("hub", "agent", "tool", "machine", "room")}
    parts["other"] = max(0.0, used - sum(parts.values()))
    return parts


def raise_score(pid: int, want: int) -> None:
    try:
        path = Path(f"/proc/{pid}/oom_score_adj")
        if int(path.read_text()) < want:
            path.write_text(str(want))
    except (OSError, ValueError):  # væk, eller ikke vores
        pass


def spare(cmd: list[str], want: int = AGENT) -> list[str]:
    """Kommandoen, så den og alt, den starter, må undværes før resten af serveren. Programmet skiftes ind i den samme proces, så nummeret er det samme."""
    if not cmd or not os.path.isfile("/bin/sh") or not ("/" in cmd[0] and os.access(cmd[0], os.X_OK)):
        return cmd  # findes programmet ikke, skal fejlen være den samme som altid
    return ["/bin/sh", "-c", f"{raising(want)}; exec \"$@\"", "sh", *cmd]


def raising(want: int = AGENT) -> str:
    return f"export {MARK}=1; {{ read -r a </proc/self/oom_score_adj && [ \"$a\" -ge {want} ] || echo {want} >/proc/self/oom_score_adj; }} 2>/dev/null"


# --- At stoppe ---

def _same(ids: set[tuple[int, str]]) -> dict[int, str]:
    """Dem, der stadig er de samme. Et nummer kan være brugt igen af et andet program."""
    left = {}
    for pid, born in ids:
        try:
            got = Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()
        except OSError:
            continue
        if got[0] != "Z" and got[19] == born and pid not in (1, os.getpid(), os.getppid()):
            left[pid] = born
    return left


def tell_agent(unit: Unit, message: str) -> bool:
    """Skriver grunden dér, hvor kommandoens fejl kommer ud, så agenten læser den som en del af svaret."""
    biggest = max(unit.procs, key=lambda p: p.mem)
    done: set[tuple[int, int]] = set()
    for pid in _same({unit.key, biggest.id}):
        try:
            fd = os.open(f"/proc/{pid}/fd/2", os.O_WRONLY | os.O_APPEND | os.O_NONBLOCK | os.O_NOCTTY)
        except OSError:
            continue
        try:
            at = os.fstat(fd)
            if (at.st_dev, at.st_ino) not in done and not os.path.samestat(at, os.stat(os.devnull)):
                os.write(fd, f"\n{message}\n".encode())
                done.add((at.st_dev, at.st_ino))
        except OSError:
            pass
        finally:
            os.close(fd)
    return bool(done)


def end_tool(unit: Unit, message: str) -> bool:
    from app import programs

    ids = {p.id for p in unit.procs}
    left = _same(ids)
    if not left:
        return False
    tell_agent(unit, message)
    programs.send(left, signal.SIGTERM)
    until = time.monotonic() + 1  # ikke længere: det kan vokse flere GB, mens der ventes
    while (left := _same(ids)) and time.monotonic() < until:
        time.sleep(0.05)
    # Det, der blev startet imens, skal med
    now = scan()
    ids |= {p.id for u in units(now) if u.key == unit.key or any(p.id in ids for p in u.procs) for p in u.procs}
    programs.send(_same(ids), signal.SIGKILL)
    return True


def end_room(unit: Unit, message: str) -> bool:
    from app import rooms

    folder = Path(unit.procs[0].room)
    try:
        if folder.parent.name == ".browser":  # et enkelt kald uden et rum. Agenten venter på det
            tell_agent(unit, message)
            rooms._end(lambda: list(_same({(p, rooms._ident(p)[1]) for p in rooms._marked(folder)})), 1)
            return True
    except OSError:
        return False

    def close() -> None:
        try:
            rooms.stop(folder.name, why=text({"what": "room"}))
        except (rooms.RoomError, OSError) as exc:
            print(f"[AI-CLI-Hub] Prøverummet {folder.name}: {exc}", flush=True)

    # Det kan tage nogle sekunder, og imens skal der stadig måles.
    threading.Thread(target=close, daemon=True).start()
    return True


# --- Hvad der er sket, og hvordan det står ---

_lock = threading.Lock()


def _write(path: Path, data: Any) -> None:
    try:
        tmp = path.with_name(f"{path.name}.{os.getpid()}")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        print(f"[AI-CLI-Hub] {path.name} kunne ikke gemmes: {exc}", flush=True)


def events() -> list[dict[str, Any]]:
    try:
        got = json.loads(LOG.read_text(encoding="utf-8"))
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def note(event: dict[str, Any]) -> None:
    with _lock:
        _write(LOG, [*events()[-9:], {**event, "at": time.time()}])


def text(event: dict[str, Any], agent: bool = False) -> str:
    from app import sprog

    what, name, gb = event["what"], event.get("name", ""), str(event.get("gb", ""))
    da = gb.replace(".", ",")
    if what == "room":
        return sprog.pick("hukommelsen næsten var brugt op", "the memory was almost used up")
    if what == "wait":
        return sprog.pick("Der er ikke meget hukommelse tilbage. Nye opgaver venter, til der er plads.", "There isn't much memory left. New tasks wait until there is room.")
    if what == "kernel":
        return sprog.pick("Serveren lukkede selv et program, fordi hukommelsen var brugt op.", "The server closed a program itself because the memory was used up.")
    if event.get("kind") == "room":
        return sprog.pick(f"Prøverummet {name} blev lukket, fordi hukommelsen næsten var brugt op. Det brugte {da} GB.",
                          f"The test room {name} was closed because the memory was almost used up. It used {gb} GB.")
    said = (sprog.pick(f"{name} blev stoppet. Det brugte {da} GB hukommelse og blev ved med at vokse, så serveren var ved at løbe tør.",
                       f"{name} was stopped. It used {gb} GB of memory and kept growing, so the server was running out.") if event.get("why") == "fart" else
            sprog.pick(f"{name} blev stoppet, fordi hukommelsen næsten var brugt op. Det brugte {da} GB.",
                       f"{name} was stopped because the memory was almost used up. It used {gb} GB."))
    if agent:
        said = f"[AI CLI Hub] {said} " + (
            sprog.pick("Det er anden gang, og det går galt igen, hvis du prøver igen. Stop her, og fortæl brugeren, hvad der skete.",
                       "This is the second time, and it will fail again if you retry. Stop here and tell the user what happened.") if event.get("again") else
            sprog.pick("Start det ikke igen på samme måde. Find først ud af, hvorfor det bruger så meget, og del arbejdet op i mindre stykker.",
                       "Do not start it again the same way. First find out why it uses so much, and split the work into smaller pieces."))
    return said


guard = Guard()
_running = False
_admitted = -1e9
_held: dict[str, float] = {}


def _now() -> tuple[int, float]:
    if _running and guard.active():
        return guard.level, guard.since
    try:
        got = json.loads(SHARED.read_text(encoding="utf-8"))
        return (int(got["level"]), float(got.get("since") or 0)) if time.time() - got["at"] < 30 else (0, 0.0)
    except (OSError, ValueError, KeyError, TypeError):
        return 0, 0.0


def level() -> int:
    """Trinnet lige nu, også når der spørges fra en anden udgave af hubben eller en af agenternes kommandoer."""
    return _now()[0]


def may_begin(busy: bool) -> bool:
    """Må der begyndes på noget nyt? Er det trangt, uden at noget er i gang, hjælper det ikke at vente. Så kommer der ét ad gangen."""
    global _admitted
    now = level()
    if now < 2:
        return True
    if not busy and time.monotonic() - _admitted > (60 if now == 2 else 600):
        _admitted = time.monotonic()
        return True
    return False


def may_send(chat_id: str, busy: bool) -> bool:
    """Det samme for en besked i køen. Den har brugeren selv skrevet, så den venter højst et minut og kommer så, én ad gangen."""
    global _admitted
    if level() < 2:
        _held.clear()
        return True
    now = time.monotonic()
    first = _held.setdefault(chat_id, now)
    if not may_begin(busy):
        if now - first < 60 or now - _admitted < 60:
            return False
        _admitted = now
    _held.pop(chat_id, None)
    return True


def room_for(gb: float) -> bool:
    """Er der plads til at holde noget åbent, som kun er for fartens skyld?"""
    r = guard.room
    return not _running or r is None or (guard.level == 0 and 100 * (r.used + gb) / r.limit < LEAVE[0] and r.free - gb > FREE_LEAVE[0] * r.reserve)


async def wait_for_room(say: Callable[[str], None], seconds: float) -> None:
    """Venter kort, før et svar begynder, mens der bliver ryddet op. Bagefter begynder det alligevel."""
    import asyncio

    until, told = time.time() + seconds, False
    # Er der gået et minut, uden at der er blevet plads, hjælper det ikke, at hver besked venter forfra.
    while (now := _now())[0] >= 2 and time.time() < min(until, now[1] + max(60, seconds)):
        if not told:
            told = True
            say("Venter på plads i hukommelsen")
        await asyncio.sleep(0.5)
    if told:
        say("Går i gang")


def notice() -> dict[str, Any] | None:
    """Det seneste, vagten greb ind i, i nogle minutter. Så kan siden vise det én gang."""
    last = (_cached() or [None])[-1]
    return {"at": last["at"], "text": text(last)} if last and time.time() - last["at"] < 300 else None


_cache: tuple[int, list[dict[str, Any]]] = (-1, [])


def _cached() -> list[dict[str, Any]]:
    global _cache
    try:
        at = LOG.stat().st_mtime_ns
    except OSError:
        return []
    if at != _cache[0]:
        _cache = (at, events())
    return _cache[1]


def status() -> dict[str, Any]:
    room = guard.room
    if room is None:
        procs = scan()
        room, guard.procs = guard._measure(procs), procs
    return {"used": round(room.used, 1), "limit": round(room.limit, 1), "fixed": room.fixed, "level": guard.level,
            "server": {"total": round(room.total, 1), "free": round(room.free, 1)},
            "parts": {k: round(v, 1) for k, v in _parts(guard.procs, room.used).items()},
            "events": [{"at": e["at"], "text": text(e)} for e in reversed(_cached())][:5]}


def start(active: Callable[[], bool], tidy: Callable[[], None], twice: Callable[[dict[str, Any]], None]) -> None:
    global _running
    if _running:
        return
    guard.active, guard.tidy, guard.twice = active, tidy, twice
    _running = True

    def loop() -> None:
        said, failed = "", 0
        while True:
            try:
                guard.round()
                said, failed = "", 0
            except Exception as exc:  # vagten må aldrig gå i stå
                failed += 1
                if failed >= 5:  # et gammelt trin må ikke blive ved med at holde køen tilbage
                    guard.level, guard.since = 0, 0.0
                if said != repr(exc):
                    print(f"[AI-CLI-Hub] Hukommelsen kunne ikke måles: {exc!r}", file=sys.stderr, flush=True)
                said = repr(exc)
            time.sleep(STEP_S)

    # Sin egen tråd: den skal også virke, når hubben selv har travlt.
    threading.Thread(target=loop, name="hukommelse", daemon=True).start()
