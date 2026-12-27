"""Sproget i hubben: dansk eller engelsk.

Siden oversættes i browseren (static/sprog.js og static/en.json). Her er det, serveren selv skriver: beskeder på telefonen
og det, agenterne får at vide om at svare på dansk."""
from __future__ import annotations

import functools
import json
from pathlib import Path

from app import filer, prefs

STATIC = Path(__file__).parent / "static"


def begin() -> None:
    """En helt ny hub følger browserens sprog. Har hubben allerede samtaler, er den på dansk, til brugeren vælger andet."""
    try:
        with prefs._LOCK:
            if "language" not in prefs._load():
                with filer.edit(prefs.FILE, {}) as data:
                    prefs._defaults(data)
                    data.setdefault("language", "da" if any((prefs.FILE.parent / "chats").glob("*.json")) else "auto")
                    data["rev"] += 1
                prefs._cache = None
    except (OSError, filer.FilFejl) as exc:
        print(f"[AI-CLI-Hub] Sproget kunne ikke gemmes: {exc}", flush=True)


def _saved() -> tuple[str, str]:
    try:
        with prefs._LOCK:
            data = prefs._load()
            return data.get("language", "da"), data.get("language_used", "")
    except (OSError, filer.FilFejl):
        return "da", ""


def english() -> bool:
    value, used = _saved()
    return (used if value == "auto" else value) == "en"


def pick(da: str, en: str) -> str:
    return en if english() else da


def page(html: str) -> str:
    """Valget skrives på siden, så den er på det rigtige sprog fra første billede, også før man er logget ind."""
    value, used = _saved()
    return html.replace('<html lang="da"', f'<html lang="da" data-sprog="{value}" data-brugt="{used}"', 1)


@functools.lru_cache(maxsize=1)
def _book() -> dict[str, str]:
    return json.loads((STATIC / "en.json").read_text(encoding="utf-8"))["tekster"]


def known(text: str) -> str:
    """En af hubbens egne, faste tekster på det valgte sprog. Er den ikke kendt, kommer den uændret tilbage."""
    return _book().get(text, text) if english() else text
