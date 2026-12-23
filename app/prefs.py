"""Det, hubben husker på tværs af enheder: kladder, de valg der bruges mest, og hvor man sidst var.

Alt ligger i DATA_DIR/prefs.json, skrevet via en midlertidig fil, så en afbrydelse aldrig efterlader den halv."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import get_current_user

FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "prefs.json"
MAX_DRAFTS = 50
MAX_TEXT = 20000
MAX_FILES = 10
_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LOCK = threading.RLock()
_cache: dict[str, Any] | None = None

router = APIRouter()


def _now() -> int:
    return int(time.time() * 1000)


def _load() -> dict[str, Any]:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache = {}
        for key in ("drafts", "favorites", "seen"):
            _cache.setdefault(key, {})
        _cache.setdefault("rev", 0)
    return _cache


def _save(data: dict[str, Any]) -> None:
    data["rev"] += 1
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_name(f"{FILE.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE)


def _empty(draft: dict[str, Any]) -> bool:
    return not draft.get("text", "").strip() and not draft.get("attachments")


def _trim(drafts: dict[str, Any]) -> None:
    # Tomme kladder bliver liggende som "ryddet", så en enhed med en gammel kopi ikke får teksten til at genopstå.
    newest = sorted(drafts, key=lambda k: drafts[k]["at"], reverse=True)
    full = [k for k in newest if not _empty(drafts[k])]
    cleared = [k for k in newest if _empty(drafts[k])]
    for key in full[MAX_DRAFTS:] + cleared[MAX_DRAFTS:]:
        del drafts[key]


def set_draft(key: str, text: str, attachments: list[dict[str, Any]], at: int, device: str) -> tuple[bool, dict[str, Any], int]:
    """Nyeste vinder. Giver (gemt, den gældende kladde, rev)."""
    with _LOCK:
        data = _load()
        now = _now()
        at = min(at or now, now + 5000)
        old = data["drafts"].get(key)
        if old and old["at"] > at:
            return False, old, data["rev"]
        files = [a for a in attachments[:MAX_FILES] if isinstance(a, dict) and len(json.dumps(a)) < 4000]
        draft = {"text": text[:MAX_TEXT], "at": at, "device": device[:40]}
        if files:
            draft["attachments"] = files
        data["drafts"][key] = draft
        _trim(data["drafts"])
        _save(data)
        return True, draft, data["rev"]


def forget(chat_id: str) -> None:
    """Samtalen er slettet."""
    with _LOCK:
        data = _load()
        had = data["drafts"].pop(chat_id, None)
        data["drafts"][chat_id] = {"text": "", "at": _now(), "device": ""}
        gone = [d for d, s in data["seen"].items() if s.get("chat") == chat_id]
        for device in gone:
            del data["seen"][device]
        if had or gone:
            _trim(data["drafts"])
            _save(data)


def count_pick(provider: str, model: str, effort: str) -> None:
    """Tæller hver sendt besked på kombinationen af agent, model og indsats."""
    if not provider or not model:
        return
    with _LOCK:
        data = _load()
        key = "|".join((provider, model, effort or ""))[:200]
        picks = data["favorites"]
        pick = picks.setdefault(key, {"provider": provider, "model": model, "effort": effort or "", "n": 0, "pin": 0})
        pick["n"] += 1
        pick["last"] = _now()
        for old in sorted((k for k in picks if not picks[k]["pin"] and k != key), key=lambda k: picks[k]["last"])[:max(0, len(picks) - 40)]:
            del picks[old]
        _save(data)


def top_picks(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Fastgjorte først (i den rækkefølge de blev fastgjort), derefter de mest brugte. Højst fire."""
    picks = [{"key": k, **v} for k, v in data["favorites"].items()]
    picks.sort(key=lambda p: (not p["pin"], p["pin"], -p["n"], -p.get("last", 0)))
    return picks[:4]


def decorate(chats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lægger kladdens første linje på samtalerne i listen, og hvornår et igangværende svar begyndte."""
    from app.chat_manager import get_active_run

    with _LOCK:
        drafts = _load()["drafts"]
        for chat in chats:
            draft = drafts.get(chat["id"])
            if draft and not _empty(draft):
                chat["draft"] = " ".join(draft["text"].split())[:80] or "vedhæftet fil"
            if chat.get("running"):
                run = get_active_run(chat["id"])
                chat["since"] = int((run or {}).get("started_at") or 0)
    return chats


def rev() -> int:
    with _LOCK:
        return _load()["rev"]


class DraftBody(BaseModel):
    text: str = ""
    attachments: list[dict[str, Any]] = []
    at: int = 0
    device: str = ""


class PickBody(BaseModel):
    key: str
    action: str


class SeenBody(BaseModel):
    chat: str
    device: str
    kind: str = ""


def _check(key: str) -> None:
    if not _KEY.match(key):
        raise HTTPException(status_code=400, detail="Ugyldigt navn")


@router.get("/api/prefs")
def api_prefs(_user: str = Depends(get_current_user)):
    with _LOCK:
        data = _load()
        return {"now": _now(), "rev": data["rev"], "drafts": data["drafts"], "favorites": top_picks(data), "seen": data["seen"]}


@router.get("/api/prefs/drafts/{chat}")
def api_draft_get(chat: str, _user: str = Depends(get_current_user)):
    _check(chat)
    with _LOCK:
        return {"now": _now(), "draft": _load()["drafts"].get(chat) or {"text": "", "at": 0, "device": ""}}


@router.put("/api/prefs/drafts/{chat}")
def api_draft_put(chat: str, body: DraftBody, _user: str = Depends(get_current_user)):
    _check(chat)
    ok, draft, number = set_draft(chat, body.text, body.attachments, body.at, body.device)
    return {"now": _now(), "ok": ok, "draft": draft, "rev": number}


@router.put("/api/prefs/favorites")
def api_pick(body: PickBody, _user: str = Depends(get_current_user)):
    with _LOCK:
        data = _load()
        pick = data["favorites"].get(body.key)
        if not pick or body.action not in ("pin", "unpin", "remove"):
            raise HTTPException(status_code=404, detail="Valget findes ikke")
        if body.action == "remove":
            del data["favorites"][body.key]
        else:
            pick["pin"] = _now() if body.action == "pin" else 0
        _save(data)
        return {"favorites": top_picks(data)}


@router.put("/api/prefs/seen")
def api_seen(body: SeenBody, _user: str = Depends(get_current_user)):
    _check(body.chat)
    _check(body.device)
    with _LOCK:
        data = _load()
        data["seen"][body.device] = {"chat": body.chat, "kind": body.kind[:12], "at": _now()}
        for device in sorted(data["seen"], key=lambda d: data["seen"][d]["at"])[:-10]:
            del data["seen"][device]
        _save(data)
        return {"rev": data["rev"]}
