"""Spar på forbruget: hvad hjælpere kører på, og hvad Rådgiveren må skrue ned for en enkelt besked."""
from __future__ import annotations

import re
from collections.abc import MutableMapping
from typing import Any

from app import accounts, prefs, smart

EFFORTS = ("low", "medium", "high", "xhigh", "max")
SIZES = ("", "small", "medium", "large", "unrestricted")  # Ultracode: fra, og hvor mange agenter
HELPERS = ("none", "few", "many")
MODEL, EFFORT = "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_SUBAGENT_EFFORT"


def cheap() -> bool:
    return prefs.helpers_model() == "cheap"


def env(env: MutableMapping[str, str], model: str, effort: str) -> None:
    """Kun standarden: en hjælper, der udtrykkeligt får en anden model eller indsats, beholder den.
    Haiku er mindre end Sonnet, og en samtale på lav eller mellem må ikke få hjælpere, der tænker mere, end den selv gør."""
    if not cheap() or "haiku" in model:
        return
    env[MODEL] = "sonnet"
    if effort in EFFORTS[2:]:
        env[EFFORT] = "medium"


def export(account: str) -> str:
    """Foran kommandoen i en terminal. Dér vælges modellen først bagefter."""
    return f"export {MODEL}=sonnet; " if cheap() and accounts.is_claude(account) else ""


def lower(want: dict[str, Any], effort: str, efforts: list[str], size: str) -> dict[str, str]:
    """Det af rådet, der er lavere end det valgte. Alt andet, også ukendte ord, ændrer ingenting."""
    out = {}
    new = want.get("effort")
    if new in efforts and new in EFFORTS and effort in EFFORTS and EFFORTS.index(new) < EFFORTS.index(effort):
        out["effort"] = new
    helpers = want.get("helpers")
    if helpers == "few" and "effort" not in out:  # lige så svær som det valgte (fx svær fejlfinding): så røres hjælperne ikke
        return out
    fewer = {"none": "", "few": "small"}.get(helpers) if helpers in HELPERS else None
    if fewer is not None and size in SIZES and SIZES.index(fewer) < SIZES.index(size):
        out["ultracode"] = fewer
    return out


def bigger(entry: dict[str, Any], provider: str, model: str) -> str | None:
    """Den større model hos samme udbyder, når den valgte er en af de mindre. Aldrig Fable (smart.model)."""
    family = accounts.family(provider)
    small = {"claude": r"haiku|sonnet", "codex": r"luna|mini|nano", "agy": r"helium|carbon", "grok": r"mini|fast"}.get(family)
    if not small or not re.search(small, model, re.I):
        return None
    big = smart.model(entry, {"claude": "opus", "codex": "", "agy": "neon", "grok": ""}[family])
    return big if big and big != model and not re.search(small, big, re.I) else None
