"""Hubbens egne JSON-filer: læses og gemmes, så det gemte ikke går tabt.

Kan en fil ikke læses, er det ikke det samme som, at den er tom. Den bliver liggende, der lægges en kopi ved siden af
(`<navn>.ødelagt-<tid>`), og der gemmes ikke oven i den, før brugeren har set det på siden og selv valgt at begynde forfra."""
from __future__ import annotations

import copy
import fcntl
import json
import os
import secrets
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))

# De filer, siden fortæller om, når de er ødelagt: hvad der står i dem, og hvad de skal være.
KNOWN: dict[str, tuple[str, type]] = {
    "chat_projects.json": ("Dine projekter", list),
    "schedules.json": ("Dine planlagte opgaver", dict),
    "reset_plans.json": ("Dine planlagte nulstillinger", dict),
    "skills.json": ("Dine skills", list),
    "machines.json": ("Dine maskiner", list),
    "container-looks.json": ("Navne og ikoner på dine containere", dict),
    "account_names.json": ("Navnene på dine konti", dict),
    "browsers.json": ("Dine forbundne browsere", dict),
    "import_status.json": ("Status på hentede chats", dict),
    "guests.json": ("Dine gæster", dict),
    "husk.json": ("Dine opgaver i Puls", dict),
    "links.json": ("Dine forbindelser", dict),
    "listen.json": ("Dine valg til tale", dict),
    "ollama.json": ("Dine valg til lokale modeller", dict),
    "prefs.json": ("Dine kladder og favoritter", dict),
    "push.json": ("Dine beskeder på telefonen", dict),
    "rc_state.json": ("Dine valg til Remote Control", dict),
    "sessions.json": ("Navnene på dine terminaler", dict),
    "sync_hidden.json": ("Listen over det, du har slettet", dict),
    "tailscale.json": ("Dine valg til Tailscale", dict),
    "vm-state.json": ("Oplysninger om dine testmaskiner", dict),
    "vm-settings.json": ("Dine valg til testmaskiner", dict),
}


class FilFejl(RuntimeError):
    """Teksten kan vises til brugeren. broken: indholdet er ødelagt. Ellers kunne filen bare ikke læses lige nu."""

    def __init__(self, path: Path, broken: bool):
        self.broken = broken
        what = KNOWN.get(path.name, (f"Filen {path.name}",))[0]
        super().__init__(f"{what} kan ikke læses, for filen {path.name} er ødelagt. Der er ikke gemt noget, og filen er ikke rørt." if broken
                         else f"{what} kan ikke læses lige nu. Der er ikke gemt noget. Prøv igen om lidt.")


def read(path: Path, default: Any) -> Any:
    """Indholdet, eller en kopi af default, når filen ikke findes. Rejser FilFejl, når den findes, men ikke kan bruges."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return copy.deepcopy(default)
    except OSError:
        raise FilFejl(path, False) from None
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, type(default)):
        _keep(path, raw)
        raise FilFejl(path, True)
    return data


def peek(path: Path, default: Any) -> Any:
    """Som read, men giver default ved en fejl. Kun til at vise eller bruge: write siger nej, så længe filen er ødelagt."""
    try:
        return read(path, default)
    except FilFejl:
        return copy.deepcopy(default)


def write(path: Path, data: Any) -> None:
    """Gemmer hele filen på én gang. Rejser FilFejl, hvis det ville ske oven i noget, der ikke kan læses."""
    path.parent.mkdir(parents=True, exist_ok=True)
    read(path, type(data)())
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = 0o600
    # Sit eget navn hver gang: to kan gemme samtidig, også to udgaver af hubben under en opdatering.
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())  # ellers kan filen være tom efter et strømsvigt
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@contextmanager
def _lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def edit(path: Path, default: Any) -> Iterator[Any]:
    """Læs, ret og gem under lås, så to samtidige ændringer ikke overskriver hinanden. Ret i det, der gives, og gem ikke selv."""
    with _lock(path):
        data = read(path, default)
        before = json.dumps(data)
        yield data
        if json.dumps(data) != before:
            write(path, data)


# --- Når en fil er ødelagt ---

def _aside(path: Path) -> Path:
    """Tiden er filens egen, så den samme ødelagte fil kun giver én kopi."""
    return path.with_name(f"{path.name}.ødelagt-{time.strftime('%Y%m%d-%H%M%S', time.localtime(path.stat().st_mtime))}")


def _keep(path: Path, raw: bytes) -> None:
    try:
        copy_ = _aside(path)
        with open(os.open(copy_, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(raw)
        print(f"[AI-CLI-Hub] {path.name} er ødelagt. Der ligger en kopi i {copy_.name}", flush=True)
    except OSError:
        pass  # der er allerede en, eller disken er fuld. Selve filen er der stadig


def broken() -> list[dict[str, str]]:
    """De ødelagte filer, som siden skal fortælle om."""
    out = []
    for name, (_what, kind) in KNOWN.items():
        try:
            read(DATA_DIR / name, kind())
        except FilFejl as exc:
            if exc.broken:
                out.append({"name": name, "text": str(exc)})
    return out


def restart(name: str) -> None:
    """Brugeren har set, at filen er ødelagt, og vil begynde forfra. Den lægges til side og bliver ikke slettet."""
    if name not in KNOWN:
        raise ValueError("Hubben kender ikke den fil")
    path = DATA_DIR / name
    with _lock(path):
        try:
            read(path, KNOWN[name][1]())
        except FilFejl as exc:
            if not exc.broken:
                raise
            path.replace(_aside(path))
