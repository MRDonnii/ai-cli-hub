"""Det navn, brugeren selv giver sine konti, f.eks. "Arbejde". Uden et navn hedder de "Claude" og "Claude (Secondary)"."""
from __future__ import annotations

import json
import os
from pathlib import Path

from app import accounts

FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "account_names.json"


def _load() -> dict[str, str]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def known(account_id: str) -> bool:
    """Kan den få et navn? Ollama er ikke en konto med login, men kan også hedde noget."""
    acc = accounts.get(account_id)
    return account_id == "ollama" or bool(acc and not acc.get("removed"))


def own(account_id: str) -> str:
    return _load().get(accounts.key(account_id), "")


def full(base: str, account_id: str) -> str:
    if (accounts.get(account_id) or {}).get("removed"):  # gamle samtaler hedder bare det samme som udbyderen
        return base
    if name := own(account_id):
        return f"{base} ({name})"
    number = accounts.number(account_id)
    return f"{base} (Konto {number})" if number > 1 else base


def clean(name: str) -> str:
    return " ".join(name.replace("(", " ").replace(")", " ").split())[:24]


def taken(account_id: str, name: str) -> bool:
    """Bruger en anden konto hos samme udbyder navnet?"""
    names, fam = _load(), accounts.family(account_id)
    return bool(name) and any(names.get(a["id"], "").casefold() == name.casefold() for a in accounts.listed(fam) if a["id"] != accounts.key(account_id))


def rename(account_id: str, name: str) -> None:
    names = {**_load(), accounts.key(account_id): clean(name)}
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: v for k, v in names.items() if v}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE)
