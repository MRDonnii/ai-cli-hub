"""Lægger en ny udgave af hubben på en ledig plads og beder vagten skifte til den uden nedetid.

Fra en terminal i containeren: python -m app.slots <mappe med kildekode>
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from app import handover

IMAGE = Path(os.environ.get("AI_HUB_IMAGE_DIR", "/opt/ai-cli-hub"))
RELEASES = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "releases"
VENDOR = "app/static/vendor"  # hentes, når Docker-billedet bygges, og følger med det


class NeedsRebuild(RuntimeError):
    """Udgaven kræver, at selve Docker-billedet bygges igen."""


def base_of(root: Path) -> int:
    try:
        return int((root / "BASE").read_text().strip())
    except (OSError, ValueError):
        return 0


def version_of(root: Path) -> str:
    found = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', (root / "app/self_update.py").read_text(encoding="utf-8"), re.M)
    if not found:
        raise RuntimeError("Den nye version mangler et versionsnummer")
    return found.group(1)


def _lines(file: Path) -> set[str]:
    if not file.is_file():
        return set()
    return {x.strip() for x in file.read_text(encoding="utf-8").splitlines() if x.strip() and not x.lstrip().startswith("#")}


def prepare(root: Path, say: Any = print) -> Path:
    """Kopierer kildekoden til en ny plads. Pladsen får først sit rigtige navn, når alt er på plads."""
    if not (root / "app/serve.py").is_file():
        raise RuntimeError("Mappen indeholder ikke en udgave af hubben, der kan skiftes til")
    if base_of(root) > base_of(IMAGE):
        raise NeedsRebuild("Den nye version kræver, at selve Docker-pakken bygges igen. Det giver en kort genstart.")
    files = sorted(p for p in (root / "app").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    files += sorted(p for p in (root / "bin").glob("*") if p.is_file()) + [p for p in (root / "requirements.txt", root / "BASE") if p.is_file()]
    print_of = hashlib.sha256()
    for p in files:
        print_of.update(str(p.relative_to(root)).encode() + b"\0" + p.read_bytes())
    slot = RELEASES / f"v{version_of(root)}-{print_of.hexdigest()[:8]}"
    if slot.is_dir():
        return slot
    tmp = RELEASES / f"tmp-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        for p in files:
            to = tmp / p.relative_to(root)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, to)
        if not (tmp / VENDOR).exists():
            (tmp / VENDOR).symlink_to(IMAGE / VENDOR)
        more = sorted(_lines(root / "requirements.txt") - _lines(IMAGE / "requirements.txt"))
        if more:
            say(f"Henter nye Python-pakker: {', '.join(more)}")
            done = subprocess.run([str(IMAGE / "venv/bin/python"), "-m", "pip", "install", "--no-cache-dir", "--target", str(tmp / "deps"), *more],
                                  capture_output=True, text=True, timeout=900)
            if done.returncode:
                raise RuntimeError(f"Nye Python-pakker kunne ikke hentes: {done.stderr.strip()[-300:]}")
        os.utime(tmp)
        tmp.rename(slot)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return slot


def supervised() -> bool:
    return bool(handover.ask("status", timeout=5))


def previous() -> Path | None:
    """Kun den plads, der faktisk afgav driften. En nyere mappe kan være en mislykket prøve."""
    now = handover.ask("status", timeout=5)
    if not now or now.get("phase") or now.get("slot") == "image":
        return None
    try:
        record = json.loads((RELEASES / "previous.json").read_text())
        if record["current"] != now["slot"] or record["image"] != version_of(IMAGE):
            return None
        name = record["slot"]
        if name != "image" and (not name.startswith("v") or Path(name).name != name):
            return None
        slot = IMAGE if name == "image" else RELEASES / name
        if slot.is_symlink() or not (slot / "app/serve.py").is_file() or not 0 < base_of(slot) <= base_of(IMAGE):
            return None
        if version_of(slot) == record["version"] and name != now["slot"]:
            return slot
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError):
        pass
    return None


def switch(slot: Path) -> dict[str, Any]:
    old = handover.ask("status", timeout=5)
    name = "image" if slot == IMAGE else slot.name
    result = handover.ask("switch", slot=name) or {"ok": False, "error": "Hubbens vagt svarede ikke"}
    # Også når der stadig ligger en ældre vagt i Docker-pakken.
    if result.get("ok") and old.get("slot") and old["slot"] != name:
        try:
            tmp = RELEASES / "previous.tmp"
            tmp.write_text(json.dumps({"current": name, "image": version_of(IMAGE), "slot": old["slot"], "version": old["version"]}))
            tmp.replace(RELEASES / "previous.json")
        except (OSError, RuntimeError, KeyError):
            print("Kunne ikke gemme den forrige udgaves navn", flush=True)
    return result


if __name__ == "__main__":
    import time

    target = prepare(Path(sys.argv[1]).resolve())
    print(f"Klar: {target.name}. Skifter...", flush=True)
    for _ in range(200):
        result = switch(target)
        if not result.get("busy"):
            break
        print(f"Venter: {result['error']}", flush=True)
        time.sleep(3)
    print(f"Kører nu {result['version']}" if result.get("ok") else f"Ikke skiftet: {result.get('error')}")
    sys.exit(0 if result.get("ok") else 1)
