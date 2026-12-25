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


def named(attachments: list[dict[str, Any]] | None) -> str:
    """Et kort navn til filer, der er sendt uden tekst."""
    items = attachments or []
    pictures = sum(bool(a.get("is_image") or _IMAGE.search(str(a.get("name") or ""))) for a in items)
    if len(items) == 1:
        return "Billede" if pictures else str(items[0].get("name") or "Fil")
    return f"{len(items)} {'billeder' if pictures == len(items) else 'filer'}" if items else ""


def said(message: dict[str, Any]) -> str:
    """Det, der blev sagt i beskeden. Er der kun sendt filer, så hvilke."""
    text = with_said(message)
    names = "" if text or message.get("role") != "user" else ", ".join(str(a.get("name")) for a in message.get("attachments") or [])
    return text or (f"[Sendte uden tekst: {names}]" if names else "")


def with_said(message: dict[str, Any]) -> str:
    """Svaret og det, brugeren skrev undervejs, i den rækkefølge det blev sagt."""
    parts = message.get("parts") or []
    if not any(p.get("t") == "said" for p in parts):
        return str(message.get("content") or "").strip()
    texts = (f"[Brugeren skrev undervejs: {p.get('content') or 'sendte filer'}]" if p.get("t") == "said" else str(p.get("text") or "").strip() for p in parts)
    return "\n\n".join(t for t in texts if t)


def headline(text: str) -> str:
    """Den første sætning i et svar som overskrift. Tom, når der ikke er en, der dur."""
    body = re.sub(r"```.*?(```|\Z)|!?\[([^\]]*)\]\([^)]*\)", lambda m: m.group(2) or "", text or "", flags=re.S)
    for line in body.splitlines():
        line = re.sub(r"[*_`#>|]", "", line).strip(" -")
        if re.search(r"\w{2}", line):
            line = re.split(r"(?<=[.!?:])\s", line)[0].rstrip(".:")
            return line if len(line) <= 56 else f"{line[:55].rsplit(' ', 1)[0]}…"
    return ""


def from_machine(model: str, text: str) -> bool:
    """Udfyldning, Claude selv sætter ind, når der ikke var noget at svare på."""
    return model == "<synthetic>" and text.strip() in ("No response requested.", "")


def note(*parts: str) -> str:
    """Oplysninger til modellen, som hverken appen eller hubben viser som en del af beskeden."""
    body = "\n\n".join(p for p in parts if p)
    return f"\n\n<system-reminder>\n{body}\n</system-reminder>" if body else ""


def since(compact: dict[str, Any] | None, msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Beskederne efter seneste nedkortning eller rydning. Er selve linjen væk, fordi samtalen er hentet på ny fra appen, tæller tiden."""
    after = (compact or {}).get("after_id")
    if not after:
        return msgs
    at = next((i for i, m in enumerate(msgs) if m.get("id") == after), None)
    if at is not None:
        return msgs[at + 1:]
    return [m for m in msgs if compact.get("at") and (m.get("created_at") or 0) > compact["at"]]
