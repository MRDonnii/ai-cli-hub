"""Skiller det, et menneske har skrevet, fra det, programmerne selv lægger ind i en samtale."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

VERSION = 4  # hæves, når reglerne ændres, så gemte samtaler fra apperne hentes en gang til

_TAGS = re.compile(
    r"<(system-reminder|task-notification|agent-message|cross-session-message|other-session|channel-message|wake|webhook-payload"
    r"|local-command-[a-z]+|command-[a-z]+|user-prompt-submit-hook|hook_context|skill)\b[^>]*>.*?</\1>", re.S)
_LONE = re.compile(r"</?(?:artifact-content-authored-by-others|pasted_content|image)\b[^>]*/?>")
_HANDOVER = re.compile(r"\[KONTEKST FRA SAMME OPGAVE.*?\[SLUT PÅ TIDLIGERE KONTEKST[^\]]*\]\s*", re.S)
_HINT = re.compile(r"\n*\[VISNING\] [^\n]*")
_SKILLS = re.compile(r"\[AKTIVE SKILLS FOR DENNE BESKED\]\n(?:- .*?)\n\n", re.S)
_FILES = re.compile(r"\[VEDHÆFTEDE FILER / BILLEDER[^\]]*\]\n((?:- [^\n]+\n?)+)\n?")
_NOISE = re.compile(
    r"\s*(\[Request interrupted by user[^\]]*\]|\[Image: original [^\]]*\]|\[Cross-session delivery notice\].*"
    r"|\[SYSTEM NOTIFICATION.*|This session is being continued from a previous conversation.*|Caveat: The messages below were generated.*)\s*", re.S)
_IMAGE = re.compile(r"\.(png|jpe?g|webp|gif|bmp|svg)$", re.I)


def clean(text: str) -> str:
    """Beskeden uden programmernes egne tekster. Tom, når der ikke er andet tilbage."""
    t = _TAGS.sub("", text or "")
    t = _LONE.sub("", _HANDOVER.sub("", t))
    t = _HINT.sub("", _SKILLS.sub("", _FILES.sub("", t))).strip()
    return "" if _NOISE.fullmatch(t) else t


def files(text: str) -> list[dict[str, Any]]:
    """Filer, der var vedhæftet i hubben, så de kan vises som filer i stedet for som stier."""
    out: list[dict[str, Any]] = []
    for block in _FILES.findall(text or ""):
        for line in block.strip().splitlines():
            name, _, path = line[2:].partition(": ")
            p = Path(path.strip())
            item: dict[str, Any] = {"name": name.strip(), "path": str(p), "is_image": bool(_IMAGE.search(p.name))}
            if p.parent.parent.name == "uploads" and re.fullmatch(r"[a-f0-9]{8,32}", p.parent.name):
                item |= {"saved_name": p.name, "url": f"/api/chats/{p.parent.name}/files/{p.name}"}
            out.append(item)
    return out


def from_machine(model: str, text: str) -> bool:
    """Udfyldning, Claude selv sætter ind, når der ikke var noget at svare på."""
    return model == "<synthetic>" and text.strip() in ("No response requested.", "")


def note(*parts: str) -> str:
    """Oplysninger til modellen, som hverken appen eller hubben viser som en del af beskeden."""
    body = "\n\n".join(p for p in parts if p)
    return f"\n\n<system-reminder>\n{body}\n</system-reminder>" if body else ""
