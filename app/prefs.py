"""Det, hubben husker på tværs af enheder: kladder, de valg der bruges mest, og hvor man sidst var.

Alt ligger i DATA_DIR/prefs.json, skrevet via en midlertidig fil, så en afbrydelse aldrig efterlader den halv."""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import filer
from app.auth import get_current_user

FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "prefs.json"
MAX_DRAFTS = 50
MAX_TEXT = 20000
MAX_FILES = 40
_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LOCK = threading.RLock()
_cache: dict[str, Any] | None = None
_cache_sig: tuple[int, int, int] | None = None
_cache_file: Path | None = None

router = APIRouter()


def _now() -> int:
    return int(time.time() * 1000)


def _file_sig() -> tuple[int, int, int] | None:
    try:
        st = FILE.stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        return None


def _defaults(data: dict[str, Any]) -> dict[str, Any]:
    for key in ("drafts", "favorites", "seen"):
        data.setdefault(key, {})
    data.setdefault("rev", 0)
    return data


def _sync_cache(data: dict[str, Any]) -> None:
    """Efter en skrivning læses filen igen. En anden hub kan have skrevet, efter at låsen blev sluppet."""
    global _cache
    _cache = None


def _load() -> dict[str, Any]:
    """Det gemte. Må kun læses. Kan filen ikke læses lige nu, fejler det, så det gemte ikke bliver skrevet over med ingenting."""
    global _cache, _cache_sig, _cache_file
    sig = _file_sig()
    if _cache is None or _cache_file != FILE or _cache_sig != sig:
        broken = False
        try:
            data = filer.read(FILE, {})
        except filer.FilFejl as exc:
            if not exc.broken:
                raise
            data, broken = {}, True  # siden skal kunne vises. _save siger nej, til brugeren har valgt at begynde forfra
        _defaults(data)
        if broken:
            return data
        _cache = data
        _cache_sig = sig
        _cache_file = FILE
    return _cache


def _empty(draft: dict[str, Any]) -> bool:
    return not draft.get("text", "").strip() and not draft.get("attachments")


def _trim(drafts: dict[str, Any], keep: str = "") -> None:
    # Tomme kladder bliver liggende som "ryddet", så en enhed med en gammel kopi ikke får teksten til at genopstå.
    newest = sorted(drafts, key=lambda k: (k == keep, drafts[k]["at"]), reverse=True)
    full = [k for k in newest if not _empty(drafts[k])]
    cleared = [k for k in newest if _empty(drafts[k])]
    for key in full[MAX_DRAFTS:] + cleared[MAX_DRAFTS:]:
        del drafts[key]


def set_draft(key: str, text: str, attachments: list[dict[str, Any]], at: int, device: str) -> tuple[bool, dict[str, Any], int]:
    """Nyeste vinder. Giver (gemt, den gældende kladde, rev)."""
    with _LOCK:
        saved = False
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            now = _now()
            at = min(at or now, now + 5000)
            old = data["drafts"].get(key)
            if old and old["at"] > at:
                result = (False, copy.deepcopy(old), data["rev"])
            else:
                draft = {"text": text, "at": at, "device": device[:40]}
                if attachments:
                    draft["attachments"] = attachments
                data["drafts"][key] = draft
                _trim(data["drafts"], key)  # en enhed, der har været væk længe, må ikke få at vide, at den er gemt, og så er den det ikke
                data["rev"] += 1
                saved = True
                result = (True, copy.deepcopy(draft), data["rev"])
        if saved:
            _sync_cache(data)
        return result


def forget(chat_id: str) -> None:
    """Samtalen er slettet."""
    with _LOCK:
        changed = False
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            had = data["drafts"].pop(chat_id, None)
            gone = [d for d, s in data["seen"].items() if s.get("chat") == chat_id]
            for device in gone:
                del data["seen"][device]
            if had or gone:
                data["drafts"][chat_id] = {"text": "", "at": _now(), "device": ""}
                _trim(data["drafts"])
                data["rev"] += 1
                changed = True
        if changed:
            _sync_cache(data)


def count_pick(provider: str, model: str, effort: str, ultracode: str | None = None) -> None:
    """Tæller hver sendt besked på kombinationen af agent, model, indsats og Ultracode. None: det kunne ikke vælges, fx i Chat."""
    if not provider or not model:
        return
    effort = "xhigh" if effort == "ultracode" else effort
    try:
        _count(provider, model, effort, ultracode)
    except OSError:
        pass  # beskeden skal sendes alligevel


def _count(provider: str, model: str, effort: str, ultracode: str | None) -> None:
    with _LOCK:
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            key = "|".join((provider, model, effort or "", *([ultracode] if ultracode else [])))[:200]
            picks = data["favorites"]
            pick = picks.setdefault(key, {"provider": provider, "model": model, "effort": effort or "", "n": 0, "pin": 0})
            pick["n"] += 1
            pick["last"] = _now()
            if ultracode is not None:
                pick["ultracode"] = ultracode
            for old in sorted((k for k in picks if not picks[k]["pin"] and k != key), key=lambda k: picks[k]["last"])[:max(0, len(picks) - 40)]:
                del picks[old]
            data["rev"] += 1
        _sync_cache(data)


def top_picks(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Fastgjorte først (i den rækkefølge de blev fastgjort), derefter de mest brugte. Højst fire."""
    picks = [{"key": k, **v} for k, v in data["favorites"].items()]
    picks.sort(key=lambda p: (not p["pin"], p["pin"], -p["n"], -p.get("last", 0)))
    # Ultracode var et trin på indsatsen før 4.20. De gamle valg kan nu være ens med et andet.
    shown = {}
    for p in picks:
        p["effort"] = "xhigh" if p["effort"] == "ultracode" else p["effort"]
        shown.setdefault((p["provider"], p["model"], p["effort"], p.get("ultracode") or ""), p)
    return list(shown.values())[:4]


def decorate(chats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lægger kladdens første linje på samtalerne i listen, hvornår et igangværende svar begyndte, og om der er nyt."""
    from app import push
    from app.chat_manager import get_active_run

    news = push.news()
    with _LOCK:
        try:
            drafts = _load()["drafts"]
        except (OSError, filer.FilFejl):
            drafts = {}  # samtalerne skal vises alligevel
        for chat in chats:
            draft = drafts.get(chat["id"])
            if draft and not _empty(draft):
                chat["draft"] = " ".join(draft["text"].split())[:80] or "vedhæftet fil"
            new = news.get(chat["id"])
            chat["unread"] = "" if not new else "failed" if new["failed"] else "asks" if new["asks"] or chat.get("question") else "done"
            if chat.get("running"):
                run = get_active_run(chat["id"])
                chat["since"] = int((run or {}).get("started_at") or 0)
    return chats


def rev() -> int:
    with _LOCK:
        try:
            return _load()["rev"]
        except (OSError, filer.FilFejl):
            return -1


class DraftBody(BaseModel):
    text: str = ""
    attachments: list[dict[str, Any]] = []
    at: int = 0
    device: str = ""


class PickBody(BaseModel):
    key: str
    action: str


class UltracodeBody(BaseModel):
    value: Literal["", "small", "medium", "large", "unrestricted"]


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
        return {"now": _now(), "rev": data["rev"], "channel": update_channel(), "drafts": data["drafts"], "favorites": top_picks(data), "seen": data["seen"], "ultracode": data.get("ultracode", ""), "language": data.get("language", "da"), "budget": {"turns": data.get("budget_limit_turns", 0), "tokens": data.get("budget_limit_tokens", 0)}}


@router.get("/api/prefs/drafts/{chat}")
def api_draft_get(chat: str, _user: str = Depends(get_current_user)):
    _check(chat)
    with _LOCK:
        return {"now": _now(), "draft": _load()["drafts"].get(chat) or {"text": "", "at": 0, "device": ""}}


@router.put("/api/prefs/drafts/{chat}")
def api_draft_put(chat: str, body: DraftBody, _user: str = Depends(get_current_user)):
    _check(chat)
    # Der skæres aldrig noget af. Det, der er for stort, bliver på enheden, og teksten her vises for brugeren.
    if len(body.text) > MAX_TEXT:
        raise HTTPException(status_code=413, detail="Teksten er for lang til at følge med til dine andre enheder. Den er kun gemt her.")
    if len(body.attachments) > MAX_FILES or len(json.dumps(body.attachments)) > MAX_FILES * 4000:
        raise HTTPException(status_code=413, detail="Der er for mange filer til, at kladden kan følge med til dine andre enheder. Den er kun gemt her.")
    ok, draft, number = set_draft(chat, body.text, body.attachments, body.at, body.device)
    return {"now": _now(), "ok": ok, "draft": draft, "rev": number}


@router.put("/api/prefs/favorites")
def api_pick(body: PickBody, _user: str = Depends(get_current_user)):
    with _LOCK:
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            pick = data["favorites"].get(body.key)
            if not pick or body.action not in ("pin", "unpin", "remove"):
                raise HTTPException(status_code=404, detail="Valget findes ikke")
            if body.action == "remove":
                del data["favorites"][body.key]
            else:
                pick["pin"] = _now() if body.action == "pin" else 0
            data["rev"] += 1
        _sync_cache(data)
        return {"favorites": top_picks(data)}


def update_channel() -> str:
    with _LOCK:
        return "stable" if _load().get("channel") == "stable" else "beta"


class ChannelBody(BaseModel):
    channel: Literal["beta", "stable"]


@router.put("/api/prefs/channel")
def api_channel(body: ChannelBody, _user: str = Depends(get_current_user)):
    with _LOCK:
        changed = False
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            cur = "stable" if data.get("channel") == "stable" else "beta"
            if cur != body.channel:
                data["channel"] = body.channel
                data["rev"] += 1
                changed = True
        if changed:
            _sync_cache(data)
        return {"channel": body.channel}


class BudgetLimitBody(BaseModel):
    turns: int = Field(0, ge=0, le=1_000_000)  # 0: intet loft
    tokens: int = Field(0, ge=0, le=10**12)


@router.put("/api/prefs/budget")
def api_budget_limit(body: BudgetLimitBody, _user: str = Depends(get_current_user)):
    """Loftet for alle samtaler, der ikke har deres eget."""
    with _LOCK:
        changed = False
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            new = {"budget_limit_turns": body.turns, "budget_limit_tokens": body.tokens}
            if any(int(data.get(k) or 0) != v for k, v in new.items()):
                data.update(new)
                data["rev"] += 1
                changed = True
        if changed:
            _sync_cache(data)
        return {"turns": body.turns, "tokens": body.tokens}


class LanguageBody(BaseModel):
    value: Literal["auto", "da", "en"]
    used: Literal["da", "en"] = "da"


@router.put("/api/prefs/language")
def api_language(body: LanguageBody, _user: str = Depends(get_current_user)):
    """`used` er det, siden viser. Er valget Automatisk, er det kun browseren, der ved det."""
    with _LOCK:
        changed = False
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            new = {"language": body.value, "language_used": body.used}
            if any(data.get(k) != v for k, v in new.items()):
                data.update(new)
                data["rev"] += 1
                changed = True
            rev_val = data["rev"]
        if changed:
            _sync_cache(data)
        return {"rev": rev_val}


def advisor_wait() -> int:
    """Så længe rådgiveren venter på svar. 0 er slået fra."""
    with _LOCK:
        return int(_load().get("advisor", 30))


def set_advisor_wait(seconds: int) -> None:
    with _LOCK:
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            data["advisor"] = seconds
            data["rev"] += 1
        _sync_cache(data)


def ultracode_size() -> str:
    """Så mange hjælpere, brugeren sidst valgte til Ultracode. Har brugeren aldrig valgt, så mellem."""
    with _LOCK:
        return _load().get("ultracode") or "medium"


def helpers_model() -> str:
    """Hvad hjælpere bruger: en billigere model ("cheap") eller samme som samtalen ("same")."""
    with _LOCK:
        return "same" if _load().get("helpers") == "same" else "cheap"


def set_helpers_model(value: str) -> None:
    with _LOCK:
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            data["helpers"] = value
            data["rev"] += 1
        _sync_cache(data)


@router.put("/api/prefs/ultracode")
def api_ultracode(body: UltracodeBody, _user: str = Depends(get_current_user)):
    """Det, man sidst valgte. En ny samtale begynder med det, på alle enheder."""
    with _LOCK:
        changed = False
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            if data.get("ultracode", "") != body.value:
                data["ultracode"] = body.value
                data["rev"] += 1
                changed = True
            rev_val = data["rev"]
        if changed:
            _sync_cache(data)
        return {"rev": rev_val}


@router.put("/api/prefs/seen")
def api_seen(body: SeenBody, _user: str = Depends(get_current_user)):
    _check(body.chat)
    _check(body.device)
    with _LOCK:
        with filer.edit(FILE, {}) as data:
            _defaults(data)
            data["seen"][body.device] = {"chat": body.chat, "kind": body.kind[:12], "at": _now()}
            for device in sorted(data["seen"], key=lambda d: data["seen"][d]["at"])[:-10]:
                del data["seen"][device]
            data["rev"] += 1
        _sync_cache(data)
        return {"rev": data["rev"]}
