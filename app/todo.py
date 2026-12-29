"""Puls: ejerens egne opgaver og påmindelser, det daglige overblik og kommandoen husk. Ingen AI-kald.

Alt ligger i husk.json. Den læses og gemmes under lås, og en påmindelse mærkes, før den sendes, så den ikke kommer to gange,
heller ikke efter en genstart, eller når to udgaver af hubben kører side om side under en opdatering.
"""
from __future__ import annotations

import asyncio
import calendar
import json
import math
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import filer, push, sprog, styring
from app.auth import get_current_user

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
FILE = DATA_DIR / "husk.json"
PAGE = "/?side=assistent"  # siden Puls, når der trykkes på en besked
REPEATS = ("", "day", "week", "month")
BACKOFF = (60, 300, 1800)  # tog ingen enhed imod, prøves der igen så mange gange, og så er det slut
BUNDLE = 3  # flere på én gang samles i én besked, for iPhone-appen har kun plads til få
TITLE_MAX, NOTE_MAX, MOST = 200, 2000, 500
KEEP_DONE_S = 30 * 86400
LATEST = 4102444800  # år 2100
TIME_RE = re.compile(r"([01]?\d|2[0-3]):[0-5]\d")

router = APIRouter()


class Bad(ValueError):
    """Teksten kan vises til brugeren eller agenten."""


# --- Filen ---

def _shape(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data.get("tasks"), list):
        data["tasks"] = []
    if not isinstance(data.get("hidden"), dict):
        data["hidden"] = {}
    if not isinstance(data.get("digest"), dict):
        data["digest"] = {"enabled": False, "time": "08:00", "last": ""}
    return data


def _peek() -> dict[str, Any]:
    data = _shape(filer.peek(FILE, {}))
    data["tasks"] = [t for t in data["tasks"] if isinstance(t, dict) and t.get("id")]
    return data


# --- Tider og gentagelser ---

def _anchor(due: float) -> list[int]:
    """Dagen i måneden og klokkeslættet, så den 31. og sommertid ikke skrider."""
    d = datetime.fromtimestamp(due)
    return [d.day, d.hour, d.minute]


def _step(at: float, repeat: str, anchor: list[int]) -> float:
    d = datetime.fromtimestamp(at).replace(hour=anchor[1], minute=anchor[2])
    if repeat == "month":
        year, month = d.year + d.month // 12, d.month % 12 + 1
        d = d.replace(year=year, month=month, day=min(anchor[0], calendar.monthrange(year, month)[1]))
    else:
        d += timedelta(days=7 if repeat == "week" else 1)
    return d.timestamp()


def next_due(due: float | None, repeat: str, anchor: list[int] | None, now: float) -> float:
    """Den næste gang i fremtiden, efter både den nuværende og nu."""
    anchor = anchor or _anchor(due or now)
    at = _step(due or now, repeat, anchor)
    while at <= now:
        at = _step(at, repeat, anchor)
    return int(at)


def _state_of(t: dict[str, Any], now: float) -> str:
    if t.get("done_at"):
        return "done"
    if not t.get("due"):
        return "nodate"
    if t["due"] <= now:
        return "overdue"
    return "today" if datetime.fromtimestamp(t["due"]).date() == datetime.fromtimestamp(now).date() else "later"


def view(t: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    return {"id": t["id"], "title": t.get("title") or "", "note": t.get("note") or "", "due": t.get("due"), "repeat": t.get("repeat") or "",
            "done_at": t.get("done_at"), "created_at": t.get("created_at") or 0, "source": t.get("source") or "me", "chat_id": t.get("chat_id") or "",
            "state": _state_of(t, time.time() if now is None else now)}


# --- Opgaverne ---

def _clean(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "title" in fields:
        title = " ".join(str(fields["title"] or "").split())[:TITLE_MAX]
        if not title:
            raise Bad("Skriv, hvad opgaven går ud på")
        out["title"] = title
    if "note" in fields:
        out["note"] = str(fields["note"] or "").strip()[:NOTE_MAX]
    if "due" in fields:
        due = fields["due"]
        if due is not None and not (math.isfinite(due) and 0 < due < LATEST):
            raise Bad("Tidspunktet kan ikke bruges")
        out["due"] = None if due is None else int(due)
    if "repeat" in fields:
        repeat = str(fields["repeat"] or "")
        if repeat not in REPEATS:
            raise Bad("Gentagelsen kan ikke bruges")
        out["repeat"] = repeat
    if "chat_id" in fields:
        chat = str(fields["chat_id"] or "")
        out["chat_id"] = chat if re.fullmatch(r"[a-f0-9]{4,32}", chat) else ""
    return out


def tasks(now: float | None = None) -> list[dict[str, Any]]:
    """De åbne efter tid (dem uden sidst), og derefter de færdige fra den seneste uge."""
    ts = time.time() if now is None else now
    every = _peek()["tasks"]
    open_ = sorted((t for t in every if not t.get("done_at")), key=lambda t: (not t.get("due"), t.get("due") or 0, t.get("created_at") or 0))
    done = sorted((t for t in every if (t.get("done_at") or 0) > ts - 7 * 86400), key=lambda t: -t["done_at"])[:20]
    return [view(t, ts) for t in [*open_, *done]]


def due_count(now: float | None = None) -> int:
    ts = time.time() if now is None else now
    return sum(1 for t in _peek()["tasks"] if not t.get("done_at") and t.get("due") and t["due"] <= ts)


def need_count(now: float | None = None) -> int:
    """Åbne opgaver, der er til i dag eller er overskredet. Det samme, som overskriften på siden tæller."""
    return sum(1 for t in tasks(now) if t["state"] in ("overdue", "today"))


def add(title: str, note: str = "", due: float | None = None, repeat: str = "", chat_id: str = "", source: str = "me") -> dict[str, Any]:
    now = int(time.time())
    new = _clean({"title": title, "note": note, "due": due, "repeat": repeat, "chat_id": chat_id})
    if new["repeat"] and not new["due"]:
        new["due"] = next_due(None, new["repeat"], None, now)  # en gentagelse uden tid begynder en dag, uge eller måned fra nu
    task = {"id": secrets.token_hex(4), **new, "done_at": None, "created_at": now, "source": source, "reminded_at": None,
            **({"anchor": _anchor(new["due"])} if new["due"] else {})}
    with filer.edit(FILE, {}) as data:
        _shape(data)
        if sum(1 for t in data["tasks"] if not t.get("done_at")) >= MOST:
            raise Bad("Der er for mange åbne opgaver. Gør nogle færdige eller slet dem først")
        data["tasks"] = [t for t in data["tasks"] if not t.get("done_at") or t["done_at"] > now - KEEP_DONE_S]
        data["tasks"].append(task)
    return view(task, now)


def change(task_id: str, fields: dict[str, Any], done: bool | None = None) -> tuple[dict[str, Any], bool] | None:
    """Ret en opgave. En gentagen opgave, der gøres færdig, rykker til næste gang og bliver stående (moved)."""
    new = _clean(fields)
    now = int(time.time())
    moved = False
    with filer.edit(FILE, {}) as data:
        t = next((t for t in _shape(data)["tasks"] if t.get("id") == task_id), None)
        if not t:
            return None
        if "due" in new and new["due"] != t.get("due"):
            t.update(reminded_at=None, tries=0, try_at=0, anchor=_anchor(new["due"]) if new["due"] else None)
        t.update(new)
        if "due" in new and new["due"] is None and "repeat" not in new:
            t["repeat"] = ""  # uden tid er der intet at gentage
        elif t.get("repeat") and not t.get("due"):
            due = next_due(None, t["repeat"], None, now)
            t.update(due=due, anchor=_anchor(due))
        if done and t.get("repeat"):
            t.update(due=next_due(t.get("due"), t["repeat"], t.get("anchor"), now), done_at=None, reminded_at=None, tries=0, try_at=0)
            moved = True
        elif done is not None:
            t["done_at"] = (t.get("done_at") or now) if done else None
        return view(t, now), moved


def remove(task_id: str) -> bool:
    with filer.edit(FILE, {}) as data:
        left = [t for t in _shape(data)["tasks"] if t.get("id") != task_id]
        found = len(left) != len(data["tasks"])
        data["tasks"] = left
    return found


# --- Løse ender, der er lagt væk ---

def hidden() -> set[str]:
    return set(_peek()["hidden"])


def hide(key: str) -> None:
    """Nøglen indeholder, hvordan enden så ud. Ændrer den sig, får den en ny nøgle og dukker op igen."""
    with filer.edit(FILE, {}) as data:
        kept = _shape(data)["hidden"]
        kept[key[:200]] = int(time.time())
        for old in sorted(kept, key=kept.get)[:-500]:
            del kept[old]


def unhide(prefix: str) -> None:
    """Glemmer alt, der er skjult under en nøgle. Filen røres kun, når der faktisk er noget at glemme."""
    if not any(k.startswith(prefix) for k in _peek()["hidden"]):
        return
    with filer.edit(FILE, {}) as data:
        kept = _shape(data)["hidden"]
        for key in [k for k in kept if k.startswith(prefix)]:
            del kept[key]


# --- Påmindelser ---

def _ready(t: dict[str, Any], now: float) -> bool:
    if t.get("done_at") or not t.get("due") or t["due"] > now or (t.get("try_at") or 0) > now:
        return False
    told = t.get("reminded_at")
    # En gentagelse, der ikke er krydset af, minder igen, når den næste gang er nået.
    return not told or bool(t.get("repeat") and next_due(t["due"], t["repeat"], t.get("anchor"), told) <= now)


def _claim(now: float) -> list[dict[str, Any]]:
    if not any(_ready(t, now) for t in _peek()["tasks"]):  # intet at gøre, så filen ikke låses hvert halve minut
        return []
    with filer.edit(FILE, {}) as data:
        out = [t for t in _shape(data)["tasks"] if isinstance(t, dict) and _ready(t, now)]
        for t in out:
            if t.get("reminded_at"):
                t["tries"] = 0  # en ny gang, så der må prøves forfra
            t["reminded_at"] = int(now)
        return [dict(t) for t in out]


def _unsent(claimed: list[dict[str, Any]], now: float) -> None:
    """Ingen enhed tog imod: prøv igen senere, og giv op efter nogle få gange."""
    due = {t["id"]: t["due"] for t in claimed}
    with filer.edit(FILE, {}) as data:
        for t in _shape(data)["tasks"]:
            if t.get("id") in due and t.get("due") == due[t["id"]]:  # er tidspunktet ændret imens, gælder det nye
                t["tries"] = int(t.get("tries") or 0) + 1
                if t["tries"] <= len(BACKOFF):
                    t.update(reminded_at=None, try_at=int(now) + BACKOFF[t["tries"] - 1])


async def _send(title: str, body: str, topic: str) -> bool:
    try:
        return bool(await push.tell(title, body, topic=topic, link=PAGE))
    except Exception as exc:
        print(f"[AI-CLI-Hub] Påmindelsen kunne ikke sendes: {exc!r}", flush=True)
        return False


async def remind(now: float | None = None) -> int:
    """Sender de påmindelser, det er blevet tid til. Svarer, hvor mange beskeder der er forsøgt sendt."""
    ts = time.time() if now is None else now
    claimed = await asyncio.to_thread(_claim, ts)
    if not claimed:
        return 0
    if len(claimed) > BUNDLE:
        head = sprog.pick(f"Puls · {len(claimed)} påmindelser", f"Puls · {len(claimed)} reminders")
        groups = [(head, ", ".join(t["title"] for t in claimed)[:300], "husk-flere", claimed)]
    else:
        groups = [(f"Puls · {t['title'][:60]}", t.get("note", "")[:200] or sprog.pick("Det er tid.", "It's time."), f"husk-{t['id']}", [t]) for t in claimed]
    for title, body, topic, of in groups:
        if not await _send(title, body, topic):
            await asyncio.to_thread(_unsent, of, ts)
    return len(groups)


# --- Dagens overblik ---

def digest_settings() -> dict[str, Any]:
    d = _peek()["digest"]
    return {"enabled": bool(d.get("enabled")), "time": str(d.get("time") or "08:00")}


def _clock(now: float) -> tuple[str, str]:
    d = datetime.fromtimestamp(now)
    return d.strftime("%Y-%m-%d"), d.strftime("%H:%M")


def set_digest(enabled: bool, at: str, now: float | None = None) -> dict[str, Any]:
    if not TIME_RE.fullmatch(at):
        raise Bad("Skriv klokkeslættet som TT:MM")
    at = at.zfill(5)
    day, clock = _clock(time.time() if now is None else now)
    with filer.edit(FILE, {}) as data:
        d = _shape(data)["digest"]
        d.update(enabled=bool(enabled), time=at)
        if enabled and clock >= at:  # er tiden gået i dag, begynder det i morgen
            d["last"] = day
    return {"enabled": bool(enabled), "time": at}


def _claim_digest(now: float) -> bool:
    day, clock = _clock(now)

    def due(d: dict[str, Any]) -> bool:
        return bool(d.get("enabled")) and d.get("last") != day and clock >= str(d.get("time") or "08:00")

    if not due(_peek()["digest"]):
        return False
    with filer.edit(FILE, {}) as data:
        d = _shape(data)["digest"]
        if not due(d):
            return False
        d["last"] = day
        return True


async def digest(now: float | None = None) -> int:
    """Højst én gang om dagen, og kun når der er noget at fortælle."""
    ts = time.time() if now is None else now
    if not await asyncio.to_thread(_claim_digest, ts):
        return 0
    from app import overblik

    today = need_count(ts)
    loose, checks = await asyncio.gather(overblik.loose(ts), overblik.checks())
    bad = [c for c in checks if c["level"] != "ok" and not c.get("hidden")]
    lines = []
    if today:
        lines.append(sprog.pick(f"Opgaver i dag: {today}", f"Tasks today: {today}"))
    if loose:
        lines.append(sprog.pick(f"Løse ender: {len(loose)}", f"Loose ends: {len(loose)}"))
    if bad:
        names = ", ".join(sprog.pick(c["label"], overblik.ENGLISH.get(c["key"], c["label"])) for c in bad)
        lines.append(sprog.pick(f"Se på: {names}", f"Check: {names}"))
    if not lines:
        return 0
    await _send(sprog.pick("Puls · Dagens overblik", "Puls · Today's overview"), ". ".join(lines), "husk-overblik")
    return 1


async def tick(now: float | None = None) -> None:
    """Kaldes fra den stille vagt (watch.py)."""
    await remind(now)
    await digest(now)


# --- Siden ---

class TaskBody(BaseModel):
    title: str
    note: str = ""
    due: float | None = None
    repeat: Literal["", "day", "week", "month"] = ""
    chat_id: str = ""


class PatchBody(BaseModel):
    title: str | None = None
    note: str | None = None
    due: float | None = None
    repeat: Literal["", "day", "week", "month"] | None = None
    done: bool | None = None


class HideBody(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    show: bool = False  # vis igen


class DigestBody(BaseModel):
    enabled: bool
    time: str


@router.get("/api/husk")
async def api_husk(_user: str = Depends(get_current_user)):
    from app import overblik

    mine, loose, checks = await asyncio.gather(asyncio.to_thread(tasks), overblik.loose(), overblik.checks())
    return {"tasks": mine, "loose": loose, "checks": checks, "digest": digest_settings()}


@router.post("/api/husk/tasks")
async def api_add(body: TaskBody, _user: str = Depends(get_current_user)):
    try:
        return {"task": await asyncio.to_thread(add, body.title, body.note, body.due, body.repeat, body.chat_id)}
    except Bad as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/husk/tasks/{task_id}")
async def api_change(task_id: str, body: PatchBody, _user: str = Depends(get_current_user)):
    fields = {k: getattr(body, k) for k in body.model_fields_set - {"done"}}
    try:
        got = await asyncio.to_thread(change, task_id, fields, body.done)
    except Bad as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not got:
        raise HTTPException(status_code=404, detail="Opgaven findes ikke")
    return {"task": got[0], **({"moved": True} if got[1] else {})}


@router.delete("/api/husk/tasks/{task_id}")
async def api_remove(task_id: str, _user: str = Depends(get_current_user)):
    if not await asyncio.to_thread(remove, task_id):
        raise HTTPException(status_code=404, detail="Opgaven findes ikke")
    return {"ok": True}


@router.post("/api/husk/hide")
async def api_hide(body: HideBody, _user: str = Depends(get_current_user)):
    await asyncio.to_thread(unhide if body.show else hide, body.key)
    return {"ok": True}


@router.post("/api/husk/digest")
async def api_digest(body: DigestBody, _user: str = Depends(get_current_user)):
    try:
        return {"digest": await asyncio.to_thread(set_digest, body.enabled, body.time)}
    except Bad as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- Agenternes kommando ---

WORDS = {"dag": "day", "uge": "week", "måned": "month", "maaned": "month"}


def parse_time(text: str, now: float | None = None) -> int:
    """'YYYY-MM-DD HH:MM', eller 'HH:MM' for den næste gang klokken er det."""
    ts = time.time() if now is None else now
    text = " ".join(text.replace("T", " ").split())
    try:
        if TIME_RE.fullmatch(text):
            hour, minute = map(int, text.split(":"))
            d = datetime.fromtimestamp(ts).replace(hour=hour, minute=minute, second=0, microsecond=0)
            return int((d + timedelta(days=d.timestamp() <= ts)).timestamp())
        return int(datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp())
    except (ValueError, OverflowError, OSError):
        raise Bad("Skriv tiden som 'ÅÅÅÅ-MM-DD TT:MM' eller 'TT:MM'") from None


def _line(t: dict[str, Any]) -> str:
    when = datetime.fromtimestamp(t["due"]).strftime("%Y-%m-%d %H:%M") if t["due"] else "uden tid"
    every = {"day": ", hver dag", "week": ", hver uge", "month": ", hver måned"}.get(t["repeat"], "")
    mark = "færdig" if t["state"] == "done" else "forfalden" if t["state"] == "overdue" else "åben"
    return f"{t['id']}\t{mark}\t{when}{every}\t{t['title']}" + (f"\t({' '.join(t['note'].split())[:120]})" if t["note"] else "")


def command(chat_id: str, body: dict[str, Any]) -> str:
    cmd = body.get("cmd")
    if cmd == "add":
        word = str(body.get("gentag") or "")
        if word and word not in WORDS:
            raise Bad("--gentag skal være dag, uge eller måned")
        due = parse_time(str(body["tid"])) if body.get("tid") else None
        t = add(str(body.get("title") or ""), str(body.get("note") or ""), due, WORDS.get(word, ""), chat_id, "agent")
        return "Lagt i Puls:\n" + _line(t)
    if cmd == "list":
        return "\n".join(_line(t) for t in tasks()) or "Der er ingen opgaver i Puls"
    task_id = str(body.get("id") or "")
    if cmd == "done":
        if got := change(task_id, {}, True):
            return ("Rykket til næste gang:\n" if got[1] else "Færdig:\n") + _line(got[0])
    elif cmd == "delete":
        if remove(task_id):
            return "Slettet"
    else:
        raise Bad("Ukendt kommando (husk help)")
    raise Bad("Der er ingen opgave med det id (husk liste)")


@router.post("/api/husk/agent")
async def api_agent(request: Request, body: dict[str, Any]):
    # Samme adgang som kommandoen udbyder: kun agenternes egne processer, aldrig en side i en browser.
    chat_id = str(body.get("chat") or "")
    if request.headers.get("origin") or request.headers.get("sec-fetch-site") or not await styring.from_agent(request, chat_id):
        raise HTTPException(status_code=403, detail="Kun for agenter i hubben")
    if not styring.is_from(request, chat_id):
        return {"error": styring.NOT_YOURS}
    try:
        chat = await asyncio.to_thread(styring.chat_for, chat_id)  # nej til samtaler, en gæst har været med i
        return {"text": await asyncio.to_thread(command, str(chat["id"]), body)}
    except styring.Refused as exc:
        return {"error": "En gæst har været med i denne samtale, så den kan ikke bruge huskelisten" if exc.code == "guest" else "Samtalen findes ikke"}
    except (Bad, filer.FilFejl) as exc:
        return {"error": str(exc)}


HELP = """husk: brugerens egne opgaver og påmindelser i Puls. Tilføj kun noget, brugeren beder om.
  husk tilføj <titel> [--tid 'ÅÅÅÅ-MM-DD TT:MM' | 'TT:MM'] [--gentag dag|uge|måned] [--note tekst]
  husk liste
  husk færdig <id>
  husk slet <id>
  husk help
Med --tid får brugeren en besked på telefonen til den tid. 'TT:MM' er næste gang, klokken er det."""


def _call(body: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(f"http://127.0.0.1:{os.environ.get('AI_HUB_PORT', '8560')}/api/husk/agent", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "X-AI-Hub-Proof": os.environ.get("AI_HUB_PROOF", "")})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30) as res:
            return json.load(res)
    except urllib.error.HTTPError as exc:
        return {"error": "Hubben sagde nej" if exc.code == 403 else "Hubben kender ikke kommandoen"}
    except (OSError, ValueError):
        return {"error": "Der er ikke forbindelse til hubben"}


def parse_args(argv: list[str]) -> dict[str, Any]:
    word, rest = argv[0], list(argv[1:])
    if word in ("liste", "list"):
        return {"cmd": "list"}
    if word in ("færdig", "faerdig", "slet"):
        if len(rest) != 1:
            raise Bad(f"Skriv: husk {word} <id>")
        return {"cmd": "delete" if word == "slet" else "done", "id": rest[0]}
    if word not in ("tilføj", "tilfoej"):
        raise Bad("Ukendt kommando (husk help)")
    out: dict[str, Any] = {"cmd": "add"}
    title: list[str] = []
    while rest:
        a = rest.pop(0)
        flag, eq, value = a.partition("=")
        if flag in ("--tid", "--gentag", "--note"):
            if not eq and not rest:
                raise Bad(f"{flag} mangler en værdi")
            out[flag[2:]] = value if eq else rest.pop(0)
        elif a.startswith("--"):
            raise Bad(f"Ukendt valg: {a}")
        else:
            title.append(a)
    out["title"] = " ".join(title)
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    try:
        body = parse_args(argv)
    except Bad as exc:
        print(f"Fejl: {exc}", file=sys.stderr)
        return 2
    d = _call({**body, "chat": os.environ.get("AI_HUB_CHAT", "").strip()})
    if "error" in d:
        print(f"Fejl: {d['error']}", file=sys.stderr)
        return 1
    print(d["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
