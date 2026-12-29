"""Hubbens egne koder tages ud af miljøet, så agenter, terminaler og tmux ikke arver dem.

De fjernes i selve hubbens proces med det samme, så intet sted, der starter et program, skal huske det.
Et skift til en ny udgave rammes ikke: vagten (supervisor.py) starter den nye med sit eget miljø.
"""
from __future__ import annotations

import os
import subprocess

# Kun koder, hubben selv bruger. Agenternes kommandoer får deres eget bevis (AI_HUB_PROOF) og nøglerne til deres egne tjenester.
NAMES = ("AI_HUB_INIT_PASSWORD", "AI_HUB_TRUSTED_PROXY_SECRET", "AI_HUB_BACKUP_PASSWORD", "TS_AUTHKEY")
_kept: dict[str, str] = {}


def take() -> None:
    for name in NAMES:
        if name in os.environ:
            _kept[name] = os.environ.pop(name)


def get(name: str) -> str:
    """Koden, uanset om den er taget ud af miljøet eller sat bagefter."""
    return os.environ.get(name) or _kept.get(name, "")


def scrub_tmux() -> None:
    """En tmux-server, en ældre udgave har startet, har stadig koderne i sit fælles miljø. Uden en server sker der intet."""
    cmd = ["tmux"]
    for name in NAMES:
        cmd += ["set-environment", "-g", "-u", name, ";"]
    try:
        subprocess.run(cmd[:-1], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


take()
