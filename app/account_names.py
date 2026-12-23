"""Det navn, brugeren selv giver sine konti, f.eks. "Arbejde". Uden et navn hedder de "Claude" og "Claude (Secondary)"."""
from __future__ import annotations

import json
import os
from pathlib import Path

FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "account_names.json"
DEFAULTS = {"claude-primary": "", "claude-secondary": "Konto 2", "codex": "Primær", "codex-2": "Konto 2"}


def _key(account_id: str) -> str:
    return "codex" if account_id == "codex-1" else account_id


def _load() -> dict[str, str]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def known(account_id: str) -> bool:
    return _key(account_id) in DEFAULTS


def own(account_id: str) -> str:
    return _load().get(_key(account_id), "")


def full(base: str, account_id: str) -> str:
    name = own(account_id) or DEFAULTS[_key(account_id)]
    return f"{base} ({name})" if name else base


def rename(account_id: str, name: str) -> None:
    names = {**_load(), _key(account_id): " ".join(name.replace("(", " ").replace(")", " ").split())}
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: v for k, v in names.items() if v}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE)
