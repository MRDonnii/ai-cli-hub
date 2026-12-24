"""Når en agent siger nej: forbruget er brugt op, der skal logges ind, eller den har for travlt.

Dens egne ord bliver til en dansk sætning, og beskeder i kø til den samme konto sættes på pause, så de ikke bliver brugt op én efter én.
Pausen er et mærke (`hold`) på hver besked i køen. Derfor kan den altid ses, den overlever en genstart, og den kan aldrig blive
hængende uden en besked, man kan trykke på. Den slutter, når kontoen svarer igen, eller når brugeren selv sender beskeden.
Skal køen senere fortsætte af sig selv, står tidspunktet i hold["until"], og waiting._ready er stedet at se på det.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

Item = dict[str, Any]
USED_UP = "Forbruget er brugt op"
QUIET_S = 600  # så længe siges det kun én gang på telefonen, når det er beskeder i køen, der bliver afvist
_told: dict[str, float] = {}
_SAID = {  # ordene fra raad._REASONS som en hel sætning: dansk og engelsk
    USED_UP: ("Forbruget er brugt op.", "The quota is used up."),
    "Har for travlt lige nu": ("{who} har for travlt lige nu. Prøv igen om lidt.", "{who} is too busy right now. Try again in a moment."),
    "Skal logges ind igen": ("{who} skal logges ind igen. Det gør du under Konti og login.", "{who} needs to be signed in again. You do that under Accounts and login."),
}
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_AT = re.compile(r"(?:resets?|try again)(?: at| on)?\s+(?:([a-z]{3})[a-z]* (\d{1,2})(?:st|nd|rd|th)?,?(?: (\d{4}),?)?(?: at)? )?(\d{1,2})(?::(\d\d))?\s*([ap]m)?\b(?!\s*[dhms]\w*\b)(?: \(([\w/+-]+)\))?", re.I)
_IN = re.compile(r"(?:resets?|try again|retry) (?:in|after) ((?:\d+(?:\.\d+)?\s*[dhms][a-z]*[\s,]*(?:and )?)+)", re.I)


def plain(raw: Any) -> str:
    """Udbyderens besked uden det, der er pakket om den. ChatGPT kan sende den som JSON."""
    for _ in range(3):
        if isinstance(raw, str) and raw.lstrip().startswith("{"):
            try:
                raw = json.loads(raw)
            except ValueError:
                break
        if not isinstance(raw, dict):
            break
        raw = raw.get("error") or raw.get("message") or raw.get("detail") or json.dumps(raw)
    return str(raw or "").strip()


def reason(text: str) -> str:
    from app import raad

    return next((words for pattern, words in raad._REASONS if re.search(pattern, text, re.I)), "")


def back_at(text: str, now: float | None = None) -> int:
    """Hvornår forbruget kommer igen efter udbyderens egne ord. 0, når det ikke står der."""
    now = now or time.time()
    if m := _IN.search(text):
        size = {"d": 86400, "h": 3600, "m": 60, "s": 1}
        return int(now + sum(float(n) * size[unit.lower()] for n, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", m[1], re.I)))
    m = _AT.search(text)
    if not m or not (m[5] or m[6]) or (m[1] and m[1].lower() not in _MONTHS):
        return 0
    try:
        zone = ZoneInfo(m[7]) if m[7] else None
        here = datetime.fromtimestamp(now, zone)
        hour = int(m[4]) % 12 + 12 * (m[6].lower() == "pm") if m[6] else int(m[4])
        at = here.replace(hour=hour, minute=int(m[5] or 0), second=0, microsecond=0)
        if m[1]:
            at = at.replace(year=int(m[3] or here.year), month=_MONTHS.index(m[1].lower()) + 1, day=int(m[2]))
            if not m[3] and at < here - timedelta(days=30):  # "Jan 2", læst i december
                at = at.replace(year=at.year + 1)
        elif at <= here:
            at += timedelta(days=1)
        return int(at.timestamp())
    except (ValueError, OSError):  # et ukendt sted eller en dag, der ikke findes
        return 0


def _from_usage(account: str) -> int:
    """Det, hubben sidst så om kontoens forbrug. Der spørges ikke igen."""
    from app import usage_manager

    subs = (usage_manager._USAGE_CACHE or (0, {}))[1].get("subscriptions") or []
    ends = []
    for w in next((s.get("windows") or [] for s in subs if s.get("chat_provider") == account), []):
        try:
            if w["used_percent"] >= 100:
                ends.append(datetime.fromisoformat(str(w["resets_at"]).replace("Z", "+00:00")).timestamp())
        except (KeyError, ValueError, TypeError):
            pass
    return int(max(ends, default=0))


def look(account: str, who: str, raw: str, code: str = "", until: int = 0) -> dict[str, Any]:
    """Hvad der skal stå om en fejl. why er tom, når den ikke er en af de kendte, for så er der ingen grund til at stoppe køen."""
    why = reason(f"{raw} {code}")
    if why not in _SAID:
        return {"why": "", "da": "", "en": "", "until": 0}
    da, en = (words.format(who=who) for words in _SAID[why])
    until = (until or back_at(raw) or _from_usage(account)) if why == USED_UP else 0
    until = until // 1000 if until > 10**11 else until
    if until > time.time():
        at = datetime.fromtimestamp(until)
        day = "" if at.date() == datetime.now().date() else f"{at.day}/{at.month}"
        da += f" Det kommer igen {f'den {day} ' if day else ''}kl. {at.hour}.{at.minute:02}."
        en += f" It's back {f'on {day} ' if day else ''}at {at.hour}:{at.minute:02}."
    else:
        until = 0
    return {"why": why, "da": da, "en": en, "until": until}


def mark(account: str, no: dict[str, Any]) -> dict[str, Any]:
    return {"for": account, "why": no["da"], "until": no["until"]}


def put_back(line: list[Item], back: list[tuple[int, Item]], held: dict[str, Any]) -> list[Item]:
    """Køen med de afviste beskeder tilbage på deres pladser."""
    line = [q for q in line if all(q["id"] != item["id"] for _, item in back)]
    for at, item in sorted(back, key=lambda x: x[0]):
        line.insert(min(at, len(line)), _with(item, held))
    return line


def _with(item: Item, held: dict[str, Any]) -> Item:
    return {**{k: v for k, v in item.items() if k not in ("now", "given", "error", "advice")}, "hold": held}


def without(item: Item) -> Item:
    return {k: v for k, v in item.items() if k != "hold"}


def hold(account: str, no: dict[str, Any], chat_id: str = "", asked_for: str = "") -> bool:
    """Alt i kø til kontoen venter. asked_for: det, brugeren selv havde valgt i samtalen, fx Auto. Sandt, når noget venter i samtalen."""
    from app import chat_manager as chats

    held, waits = mark(account, no), False
    for cid in {r["id"] for r in chats._list_rows() if r["queued"] and not r["deleted"]} | ({chat_id} - {""}):
        with chats.CHAT_LOCK:
            chat = chats.load_chat(cid) or {}
            line = chat.get("queue") or []
            mine = {account, asked_for} - {""} if cid == chat_id else {account}
            new = [_with(q, held) if not q.get("error") and (q.get("provider") or chat.get("provider")) in mine else q for q in line]
            if new != line:
                chats.save_changes(cid, {"queue": new})
            waits = waits or cid == chat_id and any(q.get("hold") for q in new)
    return waits


def lift(account: str) -> None:
    """Kontoen svarer igen, så det, der ventede på den, sendes."""
    from app import chat_manager as chats, waiting

    for cid in [r["id"] for r in chats._list_rows() if account in r.get("held", ())]:
        with chats.CHAT_LOCK:
            line = (chats.load_chat(cid) or {}).get("queue") or []
            chats.save_changes(cid, {"queue": [without(q) if (q.get("hold") or {}).get("for") == account else q for q in line]})
        waiting.wake()


def told_before(account: str) -> bool:
    """Er det lige sagt på telefonen? Så skal hver besked i køen ikke sige det igen."""
    if time.time() - _told.get(account, 0.0) < QUIET_S:
        return True
    _told[account] = time.time()
    return False
