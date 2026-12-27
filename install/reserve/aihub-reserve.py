#!/usr/bin/env python3
"""Reserven: holder en kopi af hubben klar på en anden maskine og tager over, når hovedmaskinen er væk.

Kører som root på reservemaskinen. Kun Pythons eget bibliotek. Aftalen med hubben (app/reserve.py):
  * Kun én hub må køre ad gangen. De har samme logins og samme Tailscale-adresse og ville ellers logge hinanden ud.
  * Mens hovedmaskinen kører, hentes alt nyt hvert minut. Reservens hub er slukket.
  * Er hovedmaskinen væk, startes reservens hub på kopien. Den får dermed samme adresse.
  * Når hovedmaskinen kommer igen, venter dens hub, til reserven er lukket og har lagt det nye tilbage.
Intet overskrives uden kopi: er en fil ændret begge steder, gemmes den gamle i data/reserve-gemt på hovedmaskinen.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

CONFIG = Path(os.environ.get("AIHUB_RESERVE_CONFIG", "/etc/aihub-reserve.json"))
DEFAULTS: dict[str, Any] = {
    "main_ssh": "", "ssh_key": "", "known_hosts": "", "main_url": "", "main_also": [], "main_base": "", "main_container": "AI-CLI-Hub",
    "main_name": "Hovedserveren", "name": "Reserven", "base": "/srv/aihub-reserve", "listen": "0.0.0.0", "port": 8561, "own_url": "", "token": "",
    "gateway": "", "dns": [], "memory": "12g", "cpus": "5", "online": "",
    "every_s": 60, "full_s": 3600, "dead_s": 120, "off_s": 300, "idle_wait_s": 900, "keep_days": 30, "min_free_gb": 12, "auto": True, "skip": [], "shared": "/run/aihub-reserve/hovedmaskine.json",
}
NAME = "aihub-reserve"
IMAGE = "aihub-reserve:nu"

# Det, der kan hentes eller bygges igen, eller som hører til den ene maskine.
SKIP_TOP = ["data/" + n for n in ("proeverum", "logs", "downloads", "backups", "testmaskiner", "vm-locks", "vm-use", "puls", "gaesterum", "reserve-gemt",
                                  "reserve.json", "rollout.txt", "rollout-fejl.txt", "self_update.json", "fjernede-proevesamtaler", "agent-bevis")]
SKIP_TOP += ["home/" + n for n in (".cache", ".npm", ".nuget", ".dotnet", ".nv", ".aspnet", ".pytest_cache", ".local/share/NuGet", ".local/share/pnpm", ".local/share/Trash",
                                   ".local/opt/blender", ".claude/cache", ".claude/backups", ".codex/logs_2.sqlite", ".codex/.tmp", ".codex/tmp")]
SKIP_NAMES = ("node_modules", ".venv", "venv", "__pycache__", "target", ".pio", ".esphome", ".gradle", ".next", ".pytest_cache", ".ruff_cache", ".mypy_cache")
SKIP_ENDS = (".lock", ".sock", ".pid", ".tmp", "-shm", "-journal")
# Arbejdsmapper: byggerester og store filer bliver på hovedmaskinen.
ROUGH = ("home/work", "home/arbejde", "home/Codex", "home/projects/*/work")
ROUGH_NAMES = ("obj", "build", "dist", ".dart_tool")
OLD_OK = "home/.claude/projects"  # gamle samtaler herfra tages ikke med
# Programmer opdaterer sig selv på hver sin maskine, så de lægges ikke tilbage.
NOT_BACK = ("data/releases/", "data/whisper-models/", "data/vendor/", "home/.local/share/claude/", "home/.codex/packages/", "home/.local/share/uv/")
NOT_BACK_FILES = ("home/.local/bin/claude", "home/.local/bin/codex", "home/.local/bin/agy")
DB = re.compile(r"^home/\.(codex|gemini)/.*\.(sqlite3?|db)$")
WAL = re.compile(r"^home/\.(codex|gemini)/.*\.(sqlite3?|db)-wal$")


class Gone(RuntimeError):
    """Hovedmaskinen svarede ikke."""


def say(text: str) -> None:
    print(text, flush=True)


class Reserve:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = {**DEFAULTS, **cfg}
        self.base = Path(self.cfg["base"])
        self.state_dir = self.base / "state"
        for d in (self.base, self.state_dir, self.base / "data", self.base / "home"):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
        for d in ("data", "home"):
            if os.getuid() == 0:
                os.chown(self.base / d, 1000, 1000)
        self.db = sqlite3.connect(self.state_dir / "filer.sqlite", check_same_thread=False)
        self.db.execute("pragma journal_mode=wal")
        for t in ("main", "start"):  # main: hovedmaskinens filer ved seneste kopi. start: reservens egne, da den tog over
            self.db.execute(f"create table if not exists {t} (path text primary key, kind text, size int, mtime text)")
        self.state: dict[str, Any] = {"mode": "standby", "armed": False, "last_ok": 0, "last_full": 0, "error": "", "pending": False}
        try:
            self.state.update(json.loads((self.state_dir / "state.json").read_text()))
        except (OSError, ValueError):
            pass
        self.lock = threading.RLock()
        self.step = ""
        self.wish = ""          # overtag, tilbage eller synk, bestilt udefra
        self.asked_back = 0.0   # sidst hovedmaskinen bad om at få det tilbage
        self.wake = threading.Event()
        self.stopping = False
        self.bad_since = 0.0
        self.seen_main = 0.0

    # --- Små hjælpere ---

    def save(self, **changes: Any) -> None:
        with self.lock:
            self.state.update(changes)
            tmp = self.state_dir / "state.ny"
            with tmp.open("w") as f:
                json.dump(self.state, f)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(self.state_dir / "state.json")

    def ssh(self) -> list[str]:
        if not self.cfg["main_ssh"]:
            return []
        out = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3"]
        if self.cfg["ssh_key"]:
            out += ["-i", self.cfg["ssh_key"], "-o", "IdentitiesOnly=yes"]
        if self.cfg["known_hosts"]:
            out += ["-o", f"UserKnownHostsFile={self.cfg['known_hosts']}", "-o", "StrictHostKeyChecking=yes"]
        return out

    def on_main(self, script: str, data: bytes | None = None, timeout: float = 60) -> bytes:
        cmd = [*self.ssh(), self.cfg["main_ssh"], script] if self.cfg["main_ssh"] else ["bash", "-c", script]
        try:
            done = subprocess.run(cmd, input=data if data is not None else b"", capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise Gone(f"{self.cfg['main_name']} svarede ikke i tide") from exc
        if done.returncode == 255 and self.cfg["main_ssh"]:
            raise Gone(f"Der er ingen forbindelse til {self.cfg['main_name']}")
        if done.returncode:
            raise RuntimeError(done.stderr.decode(errors="replace").strip()[-300:] or f"fejl {done.returncode}")
        return done.stdout

    def rsync(self, names: list[str], source: str, target: str, to_main: bool = False) -> None:
        if not names:
            return
        there = f"{self.cfg['main_ssh']}:" if self.cfg["main_ssh"] else ""
        # -I: listen er allerede kun det, der er ændret. Uden den springer rsync filer over, der er ændret to gange i samme sekund.
        cmd = ["rsync", "-aI", "--numeric-ids", "--from0", "--files-from=-", "--timeout=60"]
        if self.cfg["main_ssh"]:
            cmd += ["-e", shlex.join(self.ssh()), "-s"]
        if not to_main:  # rsync afviser ellers filer fra lange, blandede lister, som var de ikke bestilt
            cmd.append("--trust-sender")
        cmd += [f"{source}/", f"{there}{target}/"] if to_main else [f"{there}{source}/", f"{target}/"]
        done = subprocess.run(cmd, input=b"\0".join(os.fsencode(n) for n in names), capture_output=True, timeout=3 * 3600)
        if done.returncode not in (0, 24):  # 24: en fil forsvandt imens
            err = done.stderr.decode(errors="replace").strip()[:300]
            raise (Gone if done.returncode in (10, 12, 30, 35, 255) else RuntimeError)(f"Kopieringen stoppede: {err}")

    # --- Lister over filer ---

    def _find(self, newer: float = 0) -> str:
        skip = " -o ".join(f"-path {shlex.quote(p)}" for p in [*SKIP_TOP, *self.cfg["skip"], *(f"{r}/*/{n}" for r in ROUGH for n in ROUGH_NAMES)])
        rough = " -o ".join(f"-path {shlex.quote(r + '/*')}" for r in ROUGH)
        names = " -o ".join(f"-name {shlex.quote(n)}" for n in SKIP_NAMES)
        fresh = f"-newermt @{newer:.0f} -o -newerct @{newer:.0f}" if newer else "-true"
        days = int(self.cfg["keep_days"])
        return (f"find data home \\( {skip} -o \\( -type d \\( {names} \\) \\) \\) -prune -o \\( -type f -o -type l -o -type d \\) "
                f"\\( {fresh} \\) ! \\( -type f -path '{OLD_OK}/*' -mtime +{days} \\) ! \\( -type f -size +20M \\( {rough} \\) ! -path '*/.git/*' \\) -printf '%y\\t%s\\t%T@\\t%p\\0'")

    @staticmethod
    def _parse(raw: bytes) -> dict[str, tuple[str, int, str]]:
        out: dict[str, tuple[str, int, str]] = {}
        for line in raw.split(b"\0"):
            if not line:
                continue
            kind, size, mtime, path = os.fsdecode(line).split("\t", 3)
            if path in ("data", "home") or path.endswith(SKIP_ENDS):
                continue
            # Tiden på en mappe ændrer sig hele tiden. For mapper tæller kun, at de findes.
            out[path] = (kind, 0, "") if kind == "d" else (kind, int(size), mtime[:mtime.find(".") + 7])
        return out

    def list_main(self, newer: float = 0) -> dict[str, tuple[str, int, str]]:
        # find melder fejl, når en fil forsvinder imens. Slutmærket viser, at listen er hel.
        raw = self.on_main(f"cd {shlex.quote(self.cfg['main_base'])} && test -s data/auth.json && {{ {self._find(newer)} 2>/dev/null; printf 'SLUT'; }} | gzip -1", timeout=240)
        import gzip
        raw = gzip.decompress(raw)
        if not raw.endswith(b"SLUT"):
            raise RuntimeError("Listen over filer er ikke hel")
        return self._parse(raw[:-4])

    def list_own(self) -> dict[str, tuple[str, int, str]]:
        done = subprocess.run(["bash", "-c", f"cd {shlex.quote(str(self.base))} && {self._find()} 2>/dev/null; true"], capture_output=True, timeout=600)
        return self._parse(done.stdout)

    def table(self, name: str) -> dict[str, tuple[str, int, str]]:
        return {p: (k, s, m) for p, k, s, m in self.db.execute(f"select path, kind, size, mtime from {name}")}

    def remember(self, name: str, rows: dict[str, tuple[str, int, str]], gone: list[str] | None = None, fresh: bool = False) -> None:
        with self.lock, self.db:
            if fresh:
                self.db.execute(f"delete from {name}")
            self.db.executemany(f"insert or replace into {name} values (?,?,?,?)", ((p, *r) for p, r in rows.items()))
            self.db.executemany(f"delete from {name} where path=?", ((p,) for p in gone or []))

    # --- Kopien ---

    def pull(self, full: bool) -> int:
        """Henter det nye. Svarer, hvor mange filer der blev hentet."""
        began = time.time()
        # Urene på de to maskiner kan gå lidt forkert, så der ses to minutter længere tilbage.
        there = self.list_main(0 if full else max(1.0, self.state["last_ok"] - 120))
        known = self.table("main")
        new = {p: r for p, r in there.items() if known.get(p) != r}
        gone = [p for p in known if p not in there] if full else []
        if full and len(known) > 1000 and len(gone) > len(known) * 0.5:
            raise RuntimeError(f"{len(gone)} filer ser ud til at være væk hos {self.cfg['main_name']}. Kopien er ikke rørt")
        free = shutil.disk_usage(self.base).free - sum(r[1] for p, r in new.items() if p not in known)
        if free < self.cfg["min_free_gb"] * 1e9:
            raise RuntimeError(f"Der er for lidt plads på {self.cfg['name']}")
        dbs = [p for p in new if DB.match(p)]
        dbs += [p[:-4] for p in new if WAL.match(p) and p[:-4] not in dbs]
        plain = [p for p in new if not DB.match(p) and not WAL.match(p)]
        # Samtaler og logins først. Går noget galt undervejs, er det vigtigste hentet.
        plain.sort(key=lambda p: (not p.startswith("data/"), not p.endswith((".json", ".jsonl")), p))
        for i in range(0, len(plain), 5000):
            part = plain[i:i + 5000]
            self.step = f"Henter filer ({i + len(part)} af {len(plain)})" if len(plain) > 5000 else ""
            self._clear_way(part, new)
            self.rsync(part, self.cfg["main_base"], str(self.base))
            self.remember("main", {p: new[p] for p in part})
            if self.stopping:
                raise RuntimeError("Afbrudt")
        for p in dbs:
            big = there.get(p, known.get(p, ("f", 0, "")))[1] > 100e6
            if big and not full and p in known:
                continue  # store databaser hentes kun ved den store runde
            if self._pull_db(p):
                self.remember("main", {q: new[q] for q in (p, p + "-wal") if q in new})
        for p in sorted(gone, reverse=True):
            self._remove(self.base / p)
        self.remember("main", {}, gone)
        self.step = ""
        self.save(last_ok=began, error="", **({"last_full": began} if full else {}))
        return len(new)

    def _clear_way(self, part: list[str], new: dict[str, tuple[str, int, str]]) -> None:
        """En mappe er blevet til en fil eller omvendt."""
        for p in part:
            here = self.base / p
            if here.is_dir() and not here.is_symlink() and new[p][0] != "d":
                shutil.rmtree(here, ignore_errors=True)
            elif new[p][0] == "d" and (here.is_symlink() or here.is_file()):
                here.unlink()

    @staticmethod
    def _remove(path: Path) -> None:
        try:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()  # kun tomme mapper
            else:
                path.unlink()
        except OSError:
            pass

    def _pull_db(self, path: str) -> bool:
        """En database kan blive skrevet i, mens den hentes. Kun en, der er hel, må afløse den forrige kopi."""
        room = self.state_dir / "db"
        shutil.rmtree(room, ignore_errors=True)
        room.mkdir(mode=0o700)
        try:
            self.rsync([path, path + "-wal"], self.cfg["main_base"], str(room))
        except RuntimeError as exc:
            if isinstance(exc, Gone):
                raise
            # Der er ofte ingen -wal, og så melder rsync fejl for netop den
        got = room / path
        if not got.is_file():
            return False
        try:
            with sqlite3.connect(got) as c:
                c.execute("pragma wal_checkpoint(truncate)")
                fine = c.execute("pragma quick_check").fetchone()[0] == "ok"
            c.close()
        except sqlite3.Error:
            fine = False
        if fine:
            target = self.base / path
            target.parent.mkdir(parents=True, exist_ok=True)
            for end in ("-wal", "-shm"):
                self._remove(Path(f"{target}{end}"))
            os.replace(got, target)
            if os.getuid() == 0:
                os.chown(target, 1000, 1000)
        shutil.rmtree(room, ignore_errors=True)
        return fine

    # --- Hubben i Docker ---

    def docker(self, *args: str, timeout: float = 60) -> str:
        done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        if done.returncode:
            raise RuntimeError(done.stderr.strip()[-300:])
        return done.stdout.strip()

    def fetch_image(self) -> None:
        """Samme Docker-pakke som hovedmaskinen."""
        name = shlex.quote(self.cfg["main_container"])
        want = self.on_main(f"docker container inspect -f '{{{{.Image}}}}' {name}").decode().strip()
        env = self.on_main(f"docker container inspect -f '{{{{range .Config.Env}}}}{{{{println .}}}}{{{{end}}}}' {name}").decode()
        keep = [e for e in env.splitlines() if e.startswith(("AI_HUB_", "TS_", "TAILSCALE_", "TZ=")) and not e.startswith(("AI_HUB_VMS", "AI_HUB_MEMORY", "AI_HUB_DATA_DIR", "AI_HUB_PORT"))]
        self.save(home=next((e[5:] for e in env.splitlines() if e.startswith("HOME=/")), "/home/aihub"))
        file = self.state_dir / "hub.env"
        file.touch(mode=0o600)
        file.write_text("\n".join(keep) + "\n")
        if self.state.get("image") == want:
            try:
                self.docker("image", "inspect", IMAGE)
                return
            except RuntimeError:
                pass
        if shutil.disk_usage(self.base).free < (self.cfg["min_free_gb"] + 8) * 1e9:
            raise RuntimeError(f"Der er for lidt plads på {self.cfg['name']} til hubbens program")
        self.step = "Henter hubbens program"
        a = subprocess.Popen([*self.ssh(), self.cfg["main_ssh"], f"docker save {shlex.quote(want)} | gzip -1"], stdout=subprocess.PIPE)
        b = subprocess.run(["docker", "load", "-q"], stdin=a.stdout, capture_output=True, text=True, timeout=3600)
        if a.wait() or b.returncode:
            raise RuntimeError("Hubbens program kunne ikke hentes")
        # De to maskiners Docker kan give den samme pakke hvert sit id, så det er svaret herfra, der gælder.
        got = re.findall(r"sha256:[0-9a-f]{64}|(?<=Loaded image: )\S+", b.stdout)
        if not got:
            raise RuntimeError("Hubbens program kunne ikke findes, efter at det var hentet")
        before = self.state.get("image_here")
        self.docker("tag", got[-1], IMAGE)
        self.save(image=want, image_here=got[-1])
        if before and before != got[-1]:
            subprocess.run(["docker", "image", "rm", before], capture_output=True, timeout=120)
        self.step = ""

    def start_hub(self) -> None:
        c = self.cfg
        subprocess.run(["docker", "rm", "-f", NAME], capture_output=True, timeout=130)
        own = {"url": c["own_url"], "token": c["token"], "name": c["name"], "main": c["main_name"], "active": True}
        (self.base / "data/reserve.json").write_text(json.dumps(own))
        os.chmod(self.base / "data/reserve.json", 0o600)
        if os.getuid() == 0:
            os.chown(self.base / "data/reserve.json", 1000, 1000)
        online = Path(c["online"]) if c["online"] else self.base / "tom"
        online.mkdir(parents=True, exist_ok=True)
        self.docker("run", "-d", "--name", NAME, "--restart", "no", "--stop-timeout", "100", "--env-file", str(self.state_dir / "hub.env"),
                    "-e", f"AI_HUB_RESERVE={c['name']}", "-e", "AI_HUB_DATA_DIR=/data", "-p", "8560:8560", "--memory", c["memory"], "--memory-swap", c["memory"], "--cpus", str(c["cpus"]),
                    *[x for d in c["dns"] for x in ("--dns", d)], "--log-opt", "max-size=20m", "-v", f"{self.base}/data:/data", "-v", f"{self.base}/home:{self.state['home']}",
                    "--mount", f"type=bind,source={online},target=/mnt/ai-workspace,bind-propagation=rslave", IMAGE, timeout=120)
        end = time.time() + 150
        while time.time() < end:
            if self.own_health():
                return
            time.sleep(1)
        raise RuntimeError("Reservens hub svarede ikke efter start")

    def stop_hub(self) -> None:
        try:
            self.docker("stop", "-t", "100", NAME, timeout=130)
        except RuntimeError as exc:
            if "No such container" not in str(exc):
                raise

    def hub_running(self) -> bool:
        try:
            return self.docker("container", "inspect", "-f", "{{.State.Running}}", NAME) == "true"
        except RuntimeError:
            return False

    def own_health(self) -> bool:
        return self._health("http://127.0.0.1:8560").get("ok") is True

    def hub_busy(self) -> bool:
        """Er reserven midt i et svar? Kan der ikke svares, regnes den som ledig."""
        ask = ("import glob,http.client,json,socket\nfor p in glob.glob('/run/ai-hub/hub-*.sock'):\n s=socket.socket(socket.AF_UNIX);s.settimeout(8)\n"
               " try: s.connect(p)\n except OSError: continue\n c=http.client.HTTPConnection('hub');c.sock=s;c.request('GET','/_handover/runs');d=json.loads(c.getresponse().read())\n"
               " print('travl' if d.get('runs') or d.get('behind') else 'ledig')")
        try:
            return "travl" in self.docker("exec", "-u", "1000", NAME, "python3", "-c", ask, timeout=20)
        except (RuntimeError, subprocess.TimeoutExpired):
            return False

    # --- Er hovedmaskinen der? ---

    @staticmethod
    def _health(url: str) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=4) as r:
                return dict(json.load(r))
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _ping(host: str) -> bool:
        return subprocess.run(["ping", "-c1", "-W2", host], capture_output=True, timeout=10).returncode == 0

    def main_health(self) -> dict[str, Any]:
        return self._health(self.cfg["main_url"])

    def main_host_alive(self) -> bool:
        hosts = [re.sub(r"^\w+://|[:/].*$", "", self.cfg["main_url"]), *self.cfg["main_also"]]
        return any(self._ping(h) for h in hosts)

    def main_hub_off(self) -> bool:
        """Maskinen svarer, men hubben er stoppet. Kan det ikke ses, er svaret nej."""
        try:
            out = self.on_main(f"docker container inspect -f '{{{{.State.Running}}}}' {shlex.quote(self.cfg['main_container'])} 2>/dev/null || echo ingen", timeout=20).decode().strip()
        except (RuntimeError, OSError):
            return False
        return out != "true"

    def online_self(self) -> bool:
        """Er det reserven selv, der er faldet af nettet, må den ikke tage over."""
        return not self.cfg["gateway"] or self._ping(self.cfg["gateway"])

    def watch_host(self) -> None:
        """Holder øje med selve maskinen for sig, også mens en stor kopi er i gang. Filen må læses af andre på reservemaskinen,
        så de er enige om, hvornår hovedmaskinen er nede: down er sand, når den har været væk i dead_s, og reserven selv er på nettet."""
        since, was = time.time(), True
        file = Path(self.cfg["shared"])
        while not self.stopping:
            try:
                alive = self.main_host_alive() or bool(self.main_health())
                net = alive or self.online_self()
                if alive != was or not net:  # er det reserven, der er af nettet, begynder tiden forfra
                    since, was = time.time(), alive
                gone = 0 if alive else time.time() - since
                self.host = {"main": self.cfg["main_name"], "alive": alive, "since": int(since), "down": not alive and net and gone >= self.cfg["dead_s"],
                             "checked": int(time.time()), "hub": self.state["mode"]}
                file.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                tmp = file.with_suffix(".ny")
                tmp.write_text(json.dumps(self.host))
                tmp.chmod(0o644)
                tmp.replace(file)
                file.parent.chmod(0o755)
            except (OSError, subprocess.SubprocessError) as exc:
                say(f"Fejl i tjekket af {self.cfg['main_name']}: {exc}")
            time.sleep(5)

    # --- Skiftene ---

    def ready(self) -> str:
        """Tomt, når reserven kan tage over. Ellers grunden."""
        if self.state["pending"]:
            return "Det nye fra sidst er ikke lagt tilbage endnu"
        if not self.state["last_full"]:
            return "Den første kopi er ikke færdig"
        if not self.state.get("image"):
            return "Hubbens program er ikke hentet"
        if not (self.base / "data/auth.json").is_file() or not (self.base / "data/chats").is_dir():
            return "Kopien mangler vigtige filer"
        if not self.state["armed"]:
            return f"Hubben på {self.cfg['main_name']} skal opdateres først"
        return ""

    def take_over(self, why: str, chosen: bool = False) -> None:
        if reason := self.ready():
            raise RuntimeError(reason)
        say(f"Tager over: {why}")
        self.step = "Tager over"
        self.remember("start", self.list_own(), fresh=True)
        self.save(mode="active", since=time.time(), why=why, chosen=chosen, error="")
        try:
            self.start_hub()
        except (RuntimeError, subprocess.TimeoutExpired):
            self.stop_hub()
            self.save(mode="standby")
            raise
        finally:
            self.step = ""
        say("Reservens hub kører")

    def planned(self) -> None:
        """Brugeren skifter selv. Hovedmaskinens hub lukkes pænt, og intet går tabt."""
        if reason := self.ready():
            raise RuntimeError(reason)
        self.step = f"Lukker hubben på {self.cfg['main_name']}"
        name = shlex.quote(self.cfg["main_container"])
        self.on_main(f"docker stop -t 100 {name}", timeout=140)
        try:
            self.step = "Henter det sidste"
            self.pull(full=False)
            self.take_over("Du skiftede selv", chosen=True)
        except (RuntimeError, OSError, subprocess.SubprocessError):
            self.on_main(f"docker start {name}", timeout=60)
            raise

    def give_back(self, live: bool = False) -> None:
        """Lukker reservens hub og lægger det nye tilbage. live: hovedmaskinens hub kører allerede, så dens filer må ikke røres."""
        say("Giver tilbage" + (" (hovedmaskinen kører allerede)" if live else ""))
        end = time.time() + self.cfg["idle_wait_s"]
        while not live and self.hub_running() and self.hub_busy() and time.time() < end:
            self.step = "Venter på, at et svar bliver færdigt"
            if time.time() - self.asked_back > 90:
                self.step = ""
                say("Hovedmaskinen forsvandt igen. Reserven fortsætter")
                return
            time.sleep(3)
        self.step = "Lukker reservens hub"
        self.stop_hub()
        # Dobbelt-tjek lige før push(live=False): hovedmaskinens hub kan være startet imens.
        if not live and self.main_health().get("ok") is True:
            say(f"{self.cfg['main_name']} kører allerede. Gemmer ændringer i reserve-gemt i stedet for at overskrive.")
            live = True
        self.save(pending=True)
        try:
            self.step = "Lægger det nye tilbage"
            stash = self.push(live)
        except (Gone, OSError, subprocess.SubprocessError) as exc:
            self.step = ""
            if live:
                raise
            # Forbindelsen røg. Reservens egne filer er hele, så den kan fortsætte.
            say(f"Kunne ikke lægge tilbage: {exc}. Reserven starter igen")
            self.save(pending=False, error=str(exc))
            self.start_hub()
            return
        self.save(mode="standby", pending=False, returned=time.time(), stash=stash, error="")
        self.bad_since = 0.0
        self.step = ""
        say("Færdig. Hovedmaskinen har det hele igen")

    def push(self, live: bool) -> str:
        """Svarer med navnet på mappen med gamle udgaver, hvis der blev lagt noget i den."""
        begin, own, base, there = self.table("start"), self.list_own(), self.table("main"), self.list_main()

        def ours(p: str) -> bool:
            return not p.startswith(NOT_BACK) and p not in NOT_BACK_FILES and not WAL.match(p)

        changed = [p for p, r in own.items() if begin.get(p) != r and ours(p)]
        gone = [p for p in begin if p not in own and ours(p) and begin[p][0] != "d"]
        folder = time.strftime("reserve-gemt/%Y-%m-%d-%H%M%S")
        main, mine = self.cfg["main_base"], str(self.base)
        if live:
            files = [p for p in changed if own[p][0] != "d"]
            if files:
                self.on_main(f"mkdir -p {shlex.quote(f'{main}/data/{folder}')} && chown 1000:1000 {shlex.quote(f'{main}/data/reserve-gemt')} {shlex.quote(f'{main}/data/{folder}')}")
                self.rsync(files, mine, f"{main}/data/{folder}", to_main=True)
            return folder if files else ""
        both = [p for p in changed if own[p][0] != "d" and p in there and there[p] != base.get(p)]
        dead = [p for p in gone if p in there and there[p] == base.get(p)]
        wal = [f"{p}-wal" for p in changed if DB.match(p)]
        if both or dead or wal:  # hovedmaskinens udgaver gemmes, før noget skrives
            script = (f"cd {shlex.quote(main)} && mkdir -p data/{folder} && while IFS= read -r -d '' f; do [ -e \"$f\" ] || [ -L \"$f\" ] || continue; "
                      f"mkdir -p \"data/{folder}/$(dirname \"$f\")\" && cp -a \"$f\" \"data/{folder}/$f\" || exit 1; done && chown -R 1000:1000 data/reserve-gemt")
            self.on_main(script, b"".join(os.fsencode(p) + b"\0" for p in both + dead + wal), timeout=900)
        merged = self._merge(both)
        changed.sort(key=lambda p: (own[p][0] != "d", p.count("/"), p))
        self.rsync([p for p in changed if p not in merged], mine, main, to_main=True)
        if merged:
            self.rsync(sorted(merged), str(self.state_dir / "flet"), main, to_main=True)
        if dead or wal:
            self.on_main(f"cd {shlex.quote(main)} && xargs -0 -r rm -f --", b"\0".join(os.fsencode(p) for p in dead + wal))
        shutil.rmtree(self.state_dir / "flet", ignore_errors=True)
        say(f"Lagt tilbage: {len(changed)} filer, {len(merged)} flettet, {len(both) - len(merged)} afløst, {len(dead)} slettet")
        # Fra nu af er det hovedmaskinen, der tæller igen. Næste store runde retter resten af kopien.
        self.save(last_ok=min(self.state["last_ok"], time.time() - 600), last_full=1)
        return folder if both or dead else ""

    def _merge(self, both: list[str]) -> set[str]:
        """Samtaler, der er skrevet i begge steder, flettes, så ingen beskeder går tabt."""
        room, theirs = self.state_dir / "flet", self.state_dir / "deres"
        for d in (room, theirs):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(mode=0o700)
        want = [
            p for p in both
            if p.endswith(".jsonl")
            or (p.startswith("data/chats/") and p.endswith(".json"))
            or p in ("data/schedules.json", "data/prefs.json", "data/accounts.json")
        ]
        self.rsync(want, self.cfg["main_base"], str(theirs))
        done = set()
        for p in want:
            try:
                a, b = (theirs / p).read_bytes(), (self.base / p).read_bytes()
                if p.endswith(".jsonl"):
                    text = merge_lines(a, b)
                elif p == "data/schedules.json":
                    text = merge_schedules(a, b)
                elif p == "data/prefs.json":
                    text = merge_prefs(a, b)
                elif p == "data/accounts.json":
                    text = merge_accounts(a, b)
                else:
                    text = merge_chat(a, b)
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                say(f"Kunne ikke flette {p}: {exc}. Reservens udgave bruges")
                continue
            out = room / p
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(text)
            shutil.copystat(self.base / p, out)
            if os.getuid() == 0:
                for d in (out, *out.relative_to(room).parents):
                    os.chown(room / d if not Path(d).is_absolute() else d, 1000, 1000)
            done.add(p)
        shutil.rmtree(theirs, ignore_errors=True)
        return done

    # --- Runden ---

    def tick(self) -> None:
        wish, self.wish = self.wish, ""
        if self.state["mode"] == "active":
            self._tick_active(wish)
        else:
            self._tick_standby(wish)

    def _tick_active(self, wish: str) -> None:
        if self.state["pending"]:  # blev afbrudt, mens det nye blev lagt tilbage. Reservens filer er hele
            self.save(pending=False)
        if wish == "tilbage":
            self.asked_back = 0
            self.on_main(f"docker start {shlex.quote(self.cfg['main_container'])}", timeout=60)
            return
        if time.time() - self.asked_back < 30:
            self.give_back()
            return
        if self.main_health().get("ok") is True:
            # Netværket var delt, eller hovedmaskinens hub er af en ældre slags. Den, der er hjemme, har ret.
            self.give_back(live=True)
            return
        if not self.hub_running():
            say("Reservens hub er stoppet. Starter den igen")
            self.start_hub()

    def _tick_standby(self, wish: str) -> None:
        if wish == "overtag":
            self.planned()
            return
        health = self.main_health()
        now = time.time()
        if health:
            self.bad_since, self.seen_main = 0.0, now
            if bool(health.get("reserve")) != self.state["armed"] and health.get("ok"):
                self.save(armed=bool(health.get("reserve")))
        else:
            self.bad_since = self.bad_since or now
            if self._should_take_over(now - self.bad_since):
                return
        if self.state["pending"] or (not health and now - self.bad_since > 20):
            return
        full = wish == "synk" or now - self.state["last_full"] > self.cfg["full_s"]
        if full or now - self.state["last_ok"] >= self.cfg["every_s"]:
            self.pull(full)
            if full:
                self.fetch_image()

    def _should_take_over(self, gone_for: float) -> bool:
        if not self.cfg["auto"] or gone_for < self.cfg["dead_s"] or self.ready() or not self.online_self():
            return False
        if not self.main_host_alive():
            self.take_over(f"{self.cfg['main_name']} svarer ikke")
            return True
        if gone_for >= self.cfg["off_s"] and self.main_hub_off():
            self.take_over(f"Hubben på {self.cfg['main_name']} er stoppet")
            return True
        return False

    def run(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: (setattr(self, "stopping", True), self.wake.set()))
        server = ThreadingHTTPServer((self.cfg["listen"], self.cfg["port"]), handler(self))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=self.watch_host, daemon=True).start()
        while not self.stopping:
            try:
                self.tick()
            except (RuntimeError, OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
                self.step = ""
                text = str(exc) if not isinstance(exc, subprocess.SubprocessError) else "Et program svarede ikke i tide"
                if text != self.state["error"]:
                    say(f"Fejl: {text}")
                    self.save(error=text)
                self.wake.wait(10)
            self.wake.wait(5)
            self.wake.clear()
        # Reservens hub fortsætter, selv om vagten genstarter.

    def status(self) -> dict[str, Any]:
        s = self.state
        return {"mode": s["mode"], "step": self.step, "name": self.cfg["name"], "main": self.cfg["main_name"], "last_ok": int(s["last_ok"]), "ready": self.ready(),
                "since": int(s.get("since") or 0), "why": s.get("why", ""), "chosen": bool(s.get("chosen")), "pending": s["pending"], "stash": s.get("stash", ""), "returned": int(s.get("returned") or 0),
                "error": s["error"], "online": bool(self.cfg["online"]) and os.path.ismount(self.cfg["online"])}


def merge_lines(a: bytes, b: bytes) -> bytes:
    """To udgaver af en fil, der kun vokser: det fælles, så det, kun den ene har, så det, kun den anden har."""
    la, lb = a.splitlines(), b.splitlines()
    seen = set(la)
    return b"\n".join([*la, *(x for x in lb if x not in seen)]) + b"\n"


def merge_chat(a: bytes, b: bytes) -> bytes:
    """Reservens samtale er den nyeste. Beskeder, som kun hovedmaskinen har, sættes ind efter tid."""
    old, new = json.loads(a), json.loads(b)
    have = {m.get("id") for m in new["messages"]}
    extra = [m for m in old["messages"] if m.get("id") not in have]
    if extra:
        rows = [*new["messages"], *extra]
        rows.sort(key=lambda m: m.get("created_at") or 0)  # sorteringen er stabil, så resten bliver stående
        new["messages"] = rows
        new["updated_at"] = max(new.get("updated_at") or 0, old.get("updated_at") or 0)
    return json.dumps(new, ensure_ascii=False).encode()


def merge_schedules(a: bytes, b: bytes) -> bytes:
    """Fletter planlagte opgaver fra hovedmaskin og reserve uden at miste opgaver."""
    old, new = json.loads(a), json.loads(b)
    if not isinstance(old, dict) or not isinstance(new, dict):
        return b
    new_tasks = list(new.get("tasks") or [])
    seen = {t.get("id") for t in new_tasks if isinstance(t, dict) and t.get("id") is not None}
    for t in old.get("tasks") or []:
        if isinstance(t, dict) and t.get("id") is not None and t["id"] not in seen:
            new_tasks.append(t)
            seen.add(t["id"])
    new["tasks"] = new_tasks
    return json.dumps(new, indent=2, ensure_ascii=False).encode()


def merge_prefs(a: bytes, b: bytes) -> bytes:
    """Fletter kladder (nyeste vinder), favoritter og senest set mellem hovedmaskin og reserve."""
    old, new = json.loads(a), json.loads(b)
    if not isinstance(old, dict) or not isinstance(new, dict):
        return b
    drafts = new.setdefault("drafts", {})
    if isinstance(drafts, dict) and isinstance(old.get("drafts"), dict):
        for k, d in old["drafts"].items():
            if isinstance(d, dict):
                cur = drafts.get(k)
                if not isinstance(cur, dict) or int(d.get("at") or 0) > int(cur.get("at") or 0):
                    drafts[k] = d
    for section in ("favorites", "seen"):
        dst = new.setdefault(section, {})
        if isinstance(dst, dict) and isinstance(old.get(section), dict):
            for k, v in old[section].items():
                if k not in dst:
                    dst[k] = v
    for k, v in old.items():
        if k not in ("drafts", "favorites", "seen", "rev") and k not in new:
            new[k] = v
    new["rev"] = max(int(new.get("rev") or 0), int(old.get("rev") or 0)) + 1
    return json.dumps(new, ensure_ascii=False).encode()


def merge_accounts(a: bytes, b: bytes) -> bytes:
    """Fletter kontolister efter id, så tilføjede konti begge steder bevares."""
    old, new = json.loads(a), json.loads(b)
    if not isinstance(old, list) or not isinstance(new, list):
        return b
    seen = {x.get("id") for x in new if isinstance(x, dict) and x.get("id") is not None}
    merged = list(new)
    for x in old:
        if isinstance(x, dict) and x.get("id") is not None and x["id"] not in seen:
            merged.append(x)
            seen.add(x["id"])
    return json.dumps(merged, indent=2, ensure_ascii=False).encode()


def handler(r: Reserve) -> type[BaseHTTPRequestHandler]:
    class H(BaseHTTPRequestHandler):
        timeout = 15

        def _ok(self) -> bool:
            sent = self.headers.get("Authorization", "")
            if r.cfg["token"] and hmac.compare_digest(sent.encode(), f"Bearer {r.cfg['token']}".encode()):
                return True
            self._send(403, {"error": "nej"})
            return False

        def _send(self, code: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self._ok():
                self._send(200 if self.path == "/state" else 404, r.status() if self.path == "/state" else {})

        def do_POST(self) -> None:
            if not self._ok():
                return
            if self.path == "/handback":  # hovedmaskinens hub venter på os
                r.asked_back = time.time()
            elif self.path in ("/overtag", "/tilbage", "/synk"):
                r.wish = self.path[1:]
            else:
                self._send(404, {})
                return
            r.wake.set()
            self._send(200, r.status())

        def log_message(self, *_: Any) -> None:
            pass

    return H


def main() -> int:
    cfg = json.loads(CONFIG.read_text())
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "koer":
        Reserve(cfg).run()
        return 0
    if what not in ("status", "overtag", "tilbage", "synk"):
        print("Brug: aihub-reserve status | overtag | tilbage | synk")
        return 2
    c = {**DEFAULTS, **cfg}
    host = "127.0.0.1" if c["listen"] in ("", "0.0.0.0") else c["listen"]
    req = urllib.request.Request(f"http://{host}:{c['port']}/{'state' if what == 'status' else what}", method="GET" if what == "status" else "POST",
                                 headers={"Authorization": f"Bearer {c['token']}"})
    with urllib.request.urlopen(req, timeout=10) as res:
        print(json.dumps(json.load(res), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    socket.setdefaulttimeout(15)
    sys.exit(main())
