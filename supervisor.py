"""Hubbens faste vagt: holder porten åben, passer den udgave der kører, og skifter til en ny uden nedetid.

Den ligger i selve Docker-billedet og ændres kun sammen med det. Derfor bruger den kun Pythons eget bibliotek.
Hver udgave ligger i sin egen mappe (en "plads"): den i billedet eller en i DATA/releases.
Vagten og udgaven taler sammen med JSON-linjer over et socketpar:
  vagt -> udgave: activate, retire, drain, stop      udgave -> vagt: ready, active, retired, busy, failed
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

IMAGE = Path(os.environ.get("AI_HUB_IMAGE_DIR", "/opt/ai-cli-hub"))
DATA = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
RELEASES = DATA / "releases"
POINTER = RELEASES / "active.json"
RUN = Path(os.environ.get("AI_HUB_RUN_DIR", "/run/ai-hub"))
PORT = int(os.environ.get("AI_HUB_PORT", "8560"))
TRIAL_S = float(os.environ.get("AI_HUB_TRIAL_S", "12"))  # så længe står den gamle klar til at tage over igen
UNDO_S = float(os.environ.get("AI_HUB_UNDO_S", "1800"))  # så længe må en fortrudt udgave gøre sine svar færdige. Resten fortsætter i den gamle
STOP_S = 22  # så længe har hubben til at gøre pænt færdigt
VM_STOP_S = 85  # så længe har testmaskinerne. docker stop venter 100
VMS = RUN / "vms"  # her holder app/vm_inside.py styr på de testmaskiner, der kører inde i containeren


def log(text: str) -> None:
    print(f"[AI-CLI-Hub] {text}", flush=True)


def version_of(slot: Path) -> str:
    try:
        for line in (slot / "app" / "self_update.py").read_text(encoding="utf-8").splitlines():
            if line.startswith("APP_VERSION"):
                return line.split('"')[1]
    except (OSError, IndexError):
        pass
    return ""


def version_key(raw: str) -> tuple:
    nums = [int(x) if x.isdigit() else 0 for x in raw.split("-")[0].split(".")]
    return (*nums, *[0] * (4 - len(nums)))


def base_of(slot: Path) -> int:
    try:
        return int((slot / "BASE").read_text().strip())
    except (OSError, ValueError):
        return 0


def _supervisor_hash() -> str:
    try:
        return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


def get(address, path: str, timeout: float = 5) -> tuple[int, bytes]:
    """GET på porten (tal) eller på en udgaves egen private socket (sti)."""
    conn = http.client.HTTPConnection("127.0.0.1", address if isinstance(address, int) else 80, timeout=timeout)
    if not isinstance(address, int):
        conn.sock = socket.socket(socket.AF_UNIX)
        conn.sock.settimeout(timeout)
        conn.sock.connect(str(address))
    try:
        conn.request("GET", path)
        res = conn.getresponse()
        return res.status, res.read()
    finally:
        conn.close()


def machine_alive(folder: Path) -> int:
    """Processen bag en tændt testmaskine. 0, når den er slukket."""
    try:
        pid = json.loads((folder / "run.json").read_text())["pid"]
        return pid if f"process={folder.name}\0" in Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace") else 0
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def ask_machine(folder: Path, command: str) -> None:
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            s.connect(str(folder / "qmp"))
            with s.makefile("rw", encoding="utf-8") as f:
                f.readline()
                for name in ("qmp_capabilities", command):
                    f.write(json.dumps({"execute": name}) + "\n")
                    f.flush()
                    while (line := f.readline()) and not {"return", "error"} & json.loads(line).keys():
                        pass
    except (OSError, ValueError):
        pass  # den er ved at slukke, eller den svarer ikke


def machines_off(done: threading.Event) -> None:
    """Slukker testmaskinerne pænt. Ellers ville de miste strømmen, når containeren stopper."""
    try:
        VMS.mkdir(parents=True, exist_ok=True)
        (VMS / ".lukker").write_text("")  # ingen kan tændes herfra
        begun, asked = time.monotonic(), 0
        while up := [d for d in VMS.iterdir() if d.is_dir() and machine_alive(d)]:
            spent = time.monotonic() - begun
            if spent > VM_STOP_S:
                break
            if asked == 0 or (asked == 1 and spent > 20):
                asked += 1
                for d in up:
                    ask_machine(d, "system_powerdown")
            elif spent > VM_STOP_S - 5 and asked < 3:
                asked = 3
                for d in up:
                    ask_machine(d, "quit")
            time.sleep(0.2)
    except OSError as exc:
        log(f"Testmaskinerne kunne ikke slukkes pænt: {exc}")
    finally:
        done.set()


class App:
    """Én kørende udgave af hubben."""
    count = 0

    def __init__(self, slot: Path, listen: socket.socket, first: bool) -> None:
        App.count += 1
        self.slot, self.version, self.started = slot, version_of(slot), time.monotonic()
        self.private = RUN / f"hub-{os.getpid()}-{App.count}.sock"
        self.private.unlink(missing_ok=True)
        self.events: queue.Queue = queue.Queue()
        self.error = ""
        mine, theirs = socket.socketpair()
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(slot), *([str(slot / "deps")] if (slot / "deps").is_dir() else [])]),
               "PYTHONDONTWRITEBYTECODE": "1", "AI_HUB_CONTROL_FD": str(theirs.fileno()), "AI_HUB_LISTEN_FD": str(listen.fileno()),
               "AI_HUB_PRIVATE_SOCKET": str(self.private), "AI_HUB_FIRST_START": "1" if first else "0",
               "AI_HUB_SUPERVISOR_HASH": _supervisor_hash(), "AI_HUB_BASE_VERSION": str(base_of(IMAGE))}
        # Egen session: et signal til vagten rammer ikke udgaven, før vagten selv siger til.
        self.proc = subprocess.Popen([str(IMAGE / "venv/bin/python"), "-P", "-m", "app.serve"], cwd=str(slot), env=env,
                                     pass_fds=(theirs.fileno(), listen.fileno()), stdin=subprocess.DEVNULL, start_new_session=True)
        theirs.close()
        self.link = mine
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        with self.link.makefile("r", encoding="utf-8") as f:
            try:
                for line in f:
                    self.events.put(json.loads(line))
            except (OSError, ValueError):
                pass
        self.events.put({"event": "gone"})

    def send(self, cmd: str, **extra) -> None:
        try:
            self.link.sendall((json.dumps({"cmd": cmd, **extra}) + "\n").encode())
        except OSError:
            pass

    def wait(self, names: tuple[str, ...], timeout: float) -> dict:
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            try:
                msg = self.events.get(timeout=left)
            except queue.Empty:
                break
            if msg.get("event") == "failed":
                self.error = str(msg.get("error") or "")
            if msg.get("event") in (*names, "failed", "gone"):
                return msg
        return {"event": "timeout"}

    def alive(self) -> bool:
        return self.proc.poll() is None

    def end(self, timeout: float) -> None:
        try:
            self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.link.close()
        self.private.unlink(missing_ok=True)


class Supervisor:
    def __init__(self) -> None:
        self.lock = threading.Lock()  # kun ét skift ad gangen
        self.stopping = threading.Event()
        self.current: App | None = None
        self.old: App | None = None
        self.new: App | None = None  # på prøve under et skift
        self.phase = ""
        self.listen = socket.socket()
        self.listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listen.bind(("0.0.0.0", PORT))
        self.listen.listen(2048)

    # --- Pladserne ---

    def pick(self) -> Path:
        """En hentet udgave bruges kun, hvis den er nyere end den i billedet og passer til billedet."""
        try:
            slot = RELEASES / json.loads(POINTER.read_text())["slot"]
            if (slot / "app/serve.py").is_file() and base_of(slot) <= base_of(IMAGE) and version_key(version_of(slot)) > version_key(version_of(IMAGE)):
                return slot
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return IMAGE

    def point(self, slot: Path) -> None:
        link = RUN / "active"
        tmp = RUN / "active.tmp"
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(slot)
        tmp.replace(link)
        if slot == IMAGE:
            if self.pick() != IMAGE:  # en ældre bliver stående: den bruges, hvis containeren skiftes tilbage til den forrige
                POINTER.unlink(missing_ok=True)
            return
        RELEASES.mkdir(parents=True, exist_ok=True)
        new = POINTER.with_suffix(".tmp")
        new.write_text(json.dumps({"slot": slot.name}))
        new.replace(POINTER)

    def tidy(self) -> None:
        """Behold den, der kører, og den forrige. Resten fjernes."""
        keep = {a.slot for a in (self.current, self.old) if a}
        slots = sorted((p for p in RELEASES.glob("v*") if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in [s for s in slots if s not in keep][1:]:
            shutil.rmtree(p, ignore_errors=True)

    # --- Skift ---

    def healthy(self, app: App) -> str:
        """Tom tekst, når den nye udgave svarer rigtigt på det, siden skal bruge."""
        for path in ("/api/health", "/", "/static/bundle.js", "/static/bundle.css"):
            try:
                code, body = get(app.private, path, 10)
            except (OSError, http.client.HTTPException) as exc:
                return f"{path}: {exc}"
            if code != 200 or not body:
                return f"{path} svarede {code}"
            if path == "/api/health" and json.loads(body).get("version") != app.version:
                return "den svarer med en forkert version"
        return ""

    def switch(self, slot: Path) -> dict:
        if not self.lock.acquire(blocking=False):
            return {"ok": False, "busy": True, "error": "Hubben er allerede ved at skifte version"}
        try:
            return self._switch(slot)
        finally:
            self.phase = ""
            if not self.stopping.is_set():  # ellers er det stop(), der lukker den
                self.new = None
            self.lock.release()

    def _switch(self, slot: Path) -> dict:
        if slot != IMAGE and (slot.parent != RELEASES or not (slot / "app/serve.py").is_file()):
            return {"ok": False, "error": "Den nye version blev ikke fundet"}
        if base_of(slot) > base_of(IMAGE):
            return {"ok": False, "rebuild": True, "error": "Den nye version kræver, at selve Docker-pakken bygges igen"}
        if self.old and self.old.alive():
            return {"ok": False, "busy": True, "error": "Den forrige version er ved at gøre et svar færdigt"}
        old = self.current
        if not old or not old.alive():
            return {"ok": False, "busy": True, "error": "Hubben er ved at starte"}
        self.phase = "starting"
        log(f"Starter {version_of(slot)} ved siden af {old.version}")
        new = self.new = App(slot, self.listen, first=False)

        def give_up(why: str, resume: bool) -> dict:
            """Kun før den nye er sat i gang. Bagefter kan den have svar i gang, og så er det _undo."""
            log(f"{new.version} blev ikke taget i brug: {why}. {old.version} fortsætter.")
            new.proc.kill()
            new.end(5)
            if resume:
                old.send("activate", old="")
                old.wait(("active",), 20)
            return {"ok": False, "error": why}

        if new.wait(("ready",), 90)["event"] != "ready":
            return give_up(new.error or "den nye version startede ikke", False)
        bad = self.healthy(new)
        if bad:
            return give_up(bad, False)
        self.phase = "switching"
        old.send("retire")
        msg = old.wait(("retired", "busy"), 45)
        if msg["event"] == "busy":
            give_up("den gamle er midt i en opgave", False)
            return {"ok": False, "busy": True, "error": str(msg.get("what") or "Hubben er midt i en opgave")}
        if msg["event"] != "retired":
            return give_up("den gamle version kunne ikke slippe", True)
        new.send("activate", old=str(old.private))
        if new.wait(("active",), 30)["event"] != "active":
            return self._undo(new, old, new.error or "den nye version tog ikke over")
        end = time.monotonic() + TRIAL_S
        misses = 0
        while time.monotonic() < end and misses < 3 and new.alive() and not self.stopping.is_set():
            try:
                misses = 0 if get(PORT, "/api/health")[0] == 200 else misses + 1
            except (OSError, http.client.HTTPException):
                misses += 1
            time.sleep(0.5)
        if self.stopping.is_set():  # stop() lader begge gemme deres svar
            return {"ok": False, "error": "hubben blev stoppet under prøven"}
        if misses >= 3 or not new.alive():
            return self._undo(new, old, "den nye version holdt op med at svare")
        try:
            self.point(slot)
        except OSError as exc:
            try:
                self.point(old.slot)
            except OSError as restore:
                log(f"Kunne ikke gendanne henvisningen til den gamle plads. {restore}")
            return self._undo(new, old, f"kunne ikke gemme den nye plads. {exc}")
        self.current, self.old = new, old
        try:
            self.tidy()
        except OSError as exc:
            log(f"Kunne ikke rydde op i gamle udgaver. {exc}")
        old.send("drain")
        threading.Thread(target=self._let_go, args=(old,), daemon=True).start()
        log(f"{new.version} kører nu. {old.version} gør sine svar færdige og lukker.")
        return {"ok": True, "version": new.version}

    def _undo(self, new: App, old: App, why: str) -> dict:
        """Den gamle tager over igen. Den nye gør sine svar færdige, hvis den kan. Ellers fortsætter den gamle dem (app/resume.py)."""
        # En ældre udgave kender ikke force og kan sige "busy". Den har stadig porten og må derfor lukkes.
        slipped = self.answers(new)
        if slipped:
            new.send("retire", force=True)
            slipped = new.wait(("retired", "busy"), 20)["event"] == "retired"
        log(f"{new.version} blev ikke taget i brug: {why}. {old.version} fortsætter{', og den nye gør først sine svar færdige' if slipped else ''}.")
        if not slipped:
            new.proc.kill()
            new.end(5)
        old.send("activate", old=str(new.private) if slipped else "")
        if old.wait(("active",), 30)["event"] == "failed" and slipped:  # den nye siger ikke, hvad den er i gang med
            slipped = False
            new.proc.kill()
            new.end(5)
            old.send("activate", old="")
            old.wait(("active",), 30)
        if slipped:
            self.old = new
            new.send("drain")
            threading.Thread(target=self._let_go, args=(new, UNDO_S), daemon=True).start()
        return {"ok": False, "error": why}

    def answers(self, app: App) -> bool:
        """Kan den stadig sige, hvilke svar den er i gang med?"""
        try:
            return app.alive() and get(app.private, "/_handover/runs")[0] == 200
        except (OSError, http.client.HTTPException):
            return False

    def _let_go(self, old: App, limit: float = 0) -> None:
        if limit:  # den duede ikke, så den holdes der øje med
            end, misses = time.monotonic() + limit, 0
            while old.alive() and time.monotonic() < end and misses < 5 and not self.stopping.wait(1):
                misses = 0 if self.answers(old) else misses + 1
            if old.alive() and not self.stopping.is_set():
                log(f"{old.version} {'svarer ikke længere' if misses == 5 else 'blev ikke færdig i tide'}. Den lukkes, og dens svar fortsætter.")
                if misses == 5:
                    old.proc.kill()
                else:
                    old.send("stop")  # den gemmer det halve svar først
                old.end(STOP_S)
        old.proc.wait()
        old.end(1)
        if self.old is old:
            self.old = None
        log(f"{old.version} er lukket.")

    # --- Drift ---

    def serve_control(self) -> None:
        path = RUN / "control.sock"
        path.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(path))
        os.chmod(path, 0o600)
        server.listen(8)
        while True:
            conn, _ = server.accept()
            threading.Thread(target=self._answer, args=(conn,), daemon=True).start()

    def _answer(self, conn: socket.socket) -> None:
        with conn, conn.makefile("rw", encoding="utf-8") as f:
            try:
                msg = json.loads(f.readline())
                if msg.get("cmd") == "switch":
                    slot = IMAGE if msg.get("slot") == "image" else RELEASES / Path(str(msg.get("slot"))).name
                    res = self.switch(slot)
                else:
                    now, old = self.current, self.old
                    res = {"ok": True, "version": now.version if now else "", "slot": now.slot.name if now and now.slot != IMAGE else "image",
                           "base": base_of(IMAGE), "phase": self.phase, "finishing": old.version if old and old.alive() else ""}
                f.write(json.dumps(res) + "\n")
                f.flush()
            except (OSError, ValueError) as exc:
                log(f"Kald til vagten fejlede: {exc}")

    def launch(self, slot: Path, first: bool) -> bool:
        app = App(slot, self.listen, first)
        self.current = app
        if app.wait(("ready",), 120)["event"] == "ready":
            app.send("activate", old="")
            if app.wait(("active",), 90)["event"] == "active":
                self.point(slot)
                return True
        if not self.stopping.is_set():
            log(f"{app.version} startede ikke: {app.error or 'intet svar'}")
            app.proc.kill()
        app.end(5)
        return False

    def run(self) -> int:
        RUN.mkdir(parents=True, exist_ok=True)
        for p in (*RUN.glob("hub-*.sock"), VMS / ".lukker"):
            p.unlink(missing_ok=True)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: self.stopping.set())
        threading.Thread(target=self.serve_control, daemon=True).start()
        slot, first, fails = self.pick(), True, 0
        while not self.stopping.is_set():
            with self.lock:
                ok = self.launch(slot, first)
            first = False
            while ok and not self.stopping.wait(0.5):
                if self.current.alive() or self.lock.locked():
                    continue
                log(f"{self.current.version} stoppede uventet. Starter den igen, agenterne kører videre.")
                break
            if self.stopping.is_set():
                break
            fails = 1 if ok and time.monotonic() - self.current.started > 120 else fails + 1
            slot = self.current.slot
            if fails >= 3 and slot != IMAGE:
                log("Den hentede version bliver ved med at stoppe. Går tilbage til den i Docker-pakken.")
                slot, fails = IMAGE, 0
                self.point(IMAGE)
            elif fails >= 6:
                machines_off(threading.Event())
                return 1  # lad Docker starte containeren forfra
            self.stopping.wait(min(2 ** fails, 15))
        return self.stop()

    def stop(self) -> int:
        off = threading.Event()  # først af alt, for venter Docker kun kort, er hvert sekund vigtigt
        threading.Thread(target=machines_off, args=(off,), daemon=True).start()
        apps = [a for a in (self.old, self.current, self.new) if a and a.alive()]
        for a in apps:
            a.send("stop")
        end = time.monotonic() + STOP_S
        for a in apps:
            a.end(max(0.5, end - time.monotonic()))
        off.wait(VM_STOP_S + 3)
        return 0


if __name__ == "__main__":
    sys.exit(Supervisor().run())
