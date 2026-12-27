"""Den lette udgave af en samtale, som siden henter, når man skifter til den.

Det meste af en lang samtale er udskrifter og detaljer i sammenfoldede arbejdstrin, som ingen ser. De udelades her
og hentes først, når et trin foldes ud. Alle beskeder er med og står på samme plads, og teksten er uændret.
"""
from __future__ import annotations

from typing import Any

KEEP_WHOLE = 2  # de nyeste svar sendes hele, for det er dem, man folder ud
_TWICE = ("work", "tools", "steps", "phases")  # det samme som i "parts", i ældre form. Siden bruger kun "parts", når den findes


def _step(step: dict[str, Any]) -> dict[str, Any]:
    if step.get("qa"):  # et spørgsmål til brugeren vises altid i sin helhed
        return step
    drop = ("out",) if step.get("kind") == "edit" else ("out", "detail")  # stien i en rettelse viser filer og billeder
    if not any(step.get(k) for k in drop):
        return step
    return {k: v for k, v in step.items() if k not in drop}


def _answer(msg: dict[str, Any]) -> dict[str, Any]:
    slim = {k: v for k, v in msg.items() if k not in _TWICE}
    cut = False
    slim["parts"] = parts = []
    for part in msg["parts"]:
        if isinstance(part, dict) and part.get("t") == "work" and part.get("steps"):
            steps = [_step(s) for s in part["steps"]]
            cut = cut or any(a is not b for a, b in zip(steps, part["steps"]))
            part = {**part, "steps": steps}
        parts.append(part)
    if cut:  # siden henter det hele, hvis man folder ud eller søger
        slim["light"] = True
    return slim


def light(chat: dict[str, Any]) -> dict[str, Any]:
    """Samme samtale med de ældre svar trimmet. Originalen ændres ikke."""
    out, answers = [], 0
    for msg in reversed(chat.get("messages") or []):
        if msg.get("role") == "assistant":
            answers += 1
            if answers > KEEP_WHOLE and msg.get("parts"):
                msg = _answer(msg)
        out.append(msg)
    out.reverse()
    return {**chat, "messages": out}
