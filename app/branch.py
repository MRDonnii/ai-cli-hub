"""Flere svar på samme spørgsmål, kontrol af et svar og grene af en samtale.

Et ekstra svar ligger i samtalen som en almindelig besked med to felter: `alt_of` er spørgsmålets id, og `alt` er forsøgets eget navn.
Er spørgsmålet rettet, har den rettede besked de samme to felter. `picks` i samtalen siger, hvilket forsøg den fortsætter fra.
Er der allerede skrevet videre, er et ekstra svar kun til at kigge på (`aside`) og kommer ikke med i det, agenten husker.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import chat_manager as chats
from app import handover
from app.auth import get_current_user

Message = dict[str, Any]
_ANSWER_ROOM = 24_000
_STEPS_ROOM = 6_000
_checks: dict[str, asyncio.Task[None]] = {}  # nøglen er den skjulte samtale, kontrollen kører i


# --- Det, samtalen består af lige nu ---

def visible(chat: dict[str, Any]) -> list[Message]:
    """Beskederne, som samtalen fortsætter fra: af flere svar på det samme kun det valgte."""
    msgs = chat.get("messages") or []
    asked = {m.get("id") for m in msgs if m["role"] == "user"}
    main: list[Message] = []
    extra: dict[str, dict[str, list[Message]]] = {}
    for m in msgs:
        if m.get("alt_of") in asked:
            extra.setdefault(m["alt_of"], {}).setdefault(m["alt"], []).append(m)
        else:
            main.append(m)
    picks = chat.get("picks") or {}
    out: list[Message] = []
    skip = False
    for m in main:
        if m["role"] == "user":
            chosen = extra.get(m.get("id") or "", {}).get(picks.get(m.get("id")) or "")
            skip = bool(chosen)
            if not chosen or chosen[0]["role"] != "user":
                out.append(m)
            out += chosen or []
        elif not skip:
            out.append(m)
    return out


def _root(m: Message) -> str:
    return str(m.get("alt_of") or m.get("id") or "")


def _turn(view: list[Message], question_id: str) -> tuple[int, int]:
    """Hvor spørgsmålet står, og hvor svaret på det slutter."""
    at = next((i for i, m in enumerate(view) if m["role"] == "user" and _root(m) == question_id), -1)
    if at < 0:
        raise ValueError("Beskeden findes ikke mere")
    end = next((i for i in range(at + 1, len(view)) if view[i]["role"] == "user"), len(view))
    return at, end


def _said(answer: list[Message]) -> str:
    return "\n\n".join(t for m in answer if (t := str(m.get("content") or "").strip()))


# --- Et nyt svar på et spørgsmål ---

def begin(chat: dict[str, Any], want: dict[str, Any], provider: str) -> dict[str, Any]:
    """Gør klar til et ekstra svar. Giver det, svaret skal bygge på. Rejser ValueError, når det ikke kan lade sig gøre.

    `own` betyder, at forsøget har sit eget spørgsmål med: det er rettet, eller det er et nyt svar på et rettet spørgsmål.
    """
    of, alt, kind = str(want.get("of") or ""), str(want.get("alt") or ""), want.get("kind")
    if kind not in ("retry", "ask", "edit") or not re.fullmatch(r"[a-z0-9-]{4,40}", alt):
        raise ValueError("Ukendt valg")
    view = visible(chat)
    at, end = _turn(view, of)
    last = end == len(view)
    if kind != "ask" and not last:
        raise ValueError("Der er skrevet videre i samtalen. Brug Fortsæt herfra i stedet.")
    if last:
        name_session(chat)
    question, answer = view[at], view[at + 1:end]
    note, sid = "", ""
    if kind == "ask":
        note = (
            "[ET ANDET SVAR PÅ SAMME SPØRGSMÅL]\n"
            f"{_name(answer[-1].get('provider') if answer else '')} har allerede svaret sådan:\n\n{_said(answer)[:_ANSWER_ROOM]}\n\n"
            "Brugeren vil høre, hvad du selv mener. Giv dit eget fulde svar på spørgsmålet, og sig kort, hvis du er uenig i noget. "
            "Er opgaven allerede udført, så gør den ikke om. Se i stedet efter, om den er løst rigtigt."
        )
    elif kind == "retry" and answer and answer[-1].get("surface", chat.get("surface")) != "chat" and answer[-1].get("provider") == provider:
        # Agenten kan have rettet i filer, så den skal vide, hvad den allerede har gjort.
        sid = str(answer[-1].get("sid") or "")
        note = "Brugeren vil have et nyt forsøg på samme spørgsmål. Det, du allerede har ændret, står der stadig, så gå ud fra, hvordan det ser ud nu."
    return {
        "of": of, "alt": alt, "kind": kind, "aside": not last, "own": kind == "edit" or bool(question.get("alt_of")), "base": view[:at] if not sid else view[:end], "note": note, "sid": sid,
        "prompt": str(question.get("content") or ""), "attachments": question.get("attachments") or [],
        "skill_ids": [s["id"] for s in question.get("skills") or [] if s.get("id")],
    }


def marks(variant: dict[str, Any] | None) -> dict[str, Any]:
    """Felterne på en besked, der hører til et ekstra svar."""
    if not variant:
        return {}
    return {"alt_of": variant["of"], "alt": variant["alt"], **({"aside": True} if variant["aside"] else {})}


def place(messages: list[Message], new: Message) -> None:
    """Et ekstra svar på et ældre spørgsmål lægges ved spørgsmålet, så den nyeste besked stadig er den sidste."""
    at = len(messages)
    if new.get("aside"):
        asked = next((i for i, m in enumerate(messages) if m.get("id") == new["alt_of"]), len(messages) - 1)
        at = next((i for i in range(asked + 1, len(messages)) if messages[i]["role"] == "user" and not messages[i].get("alt_of")), len(messages))
    messages.insert(at, new)


def pick(chat: dict[str, Any], new: Message) -> dict[str, Any]:
    """Samtalen fortsætter fra et nyt ekstra svar, medmindre det kun er til at kigge på."""
    if not new.get("alt_of") or new.get("aside"):
        return {}
    return {"picks": {**(chat.get("picks") or {}), new["alt_of"]: new["alt"]}}


def name_session(chat: dict[str, Any]) -> None:
    """Svar fra før kender ikke deres egen session. Skriv den på det seneste, inden et nyt svar tager over."""
    last = next(iter(visible(chat)[-1:]), {})
    if last.get("role") == "assistant" and "sid" not in last and chat.get("last_provider") == last.get("provider"):
        key = "chat_sessions" if last.get("surface", chat.get("last_surface")) == "chat" else "provider_sessions"
        last["sid"] = (chat.get(key) or {}).get(last["provider"]) or ""


def session(chat: dict[str, Any], view: list[Message], provider: str, surface: str, saved: str | None, switched: bool) -> tuple[str | None, bool]:
    """Den session, der husker netop det svar, samtalen fortsætter fra, og om agenten skal have samtalen fortalt forfra."""
    if not any(m.get("alt_of") and not m.get("aside") for m in chat["messages"]):
        return saved, switched
    last = next((m for m in reversed(view) if m["role"] == "assistant"), {})
    if not last.get("sid"):
        # Et ekstra svar, der blev stoppet, før det fik en session: den gemte hører til et andet svar.
        return (None, True) if last.get("alt_of") else (saved, switched)
    if last.get("provider") == provider and last.get("surface", "agent") == surface:
        return last["sid"], False
    return None, True


# --- Ændringer uden et nyt svar ---

def _change(chat_id: str, change: Any) -> dict[str, Any]:
    with chats.CHAT_LOCK:
        chat = chats.load_chat(chat_id)
        if not chat:
            raise HTTPException(status_code=404, detail="Samtalen findes ikke mere")
        fields = change(chat)
        # Siden henter samtalen igen, når tallet er nyt.
        return chats.save_changes(chat_id, {**fields, "rev": int(chat.get("rev") or 0) + 1}) or chat


def _find(chat: dict[str, Any], message_id: str) -> list[Message]:
    """Samtalen til og med en besked, også når det er et svar, der ikke er valgt lige nu."""
    msgs = chat.get("messages") or []
    m = next((m for m in msgs if m.get("id") == message_id), None)
    if not m:
        raise HTTPException(status_code=404, detail="Beskeden findes ikke mere")
    view = visible({**chat, "picks": {**(chat.get("picks") or {}), _question_of(msgs, m): m.get("alt") or ""}})
    return view[: next(i for i, x in enumerate(view) if x is m) + 1]


def _question_of(msgs: list[Message], m: Message) -> str:
    if m.get("alt_of") or m["role"] == "user":
        return _root(m)
    at = next(i for i, x in enumerate(msgs) if x is m)
    return next((_root(x) for x in reversed(msgs[:at]) if x["role"] == "user" and not x.get("alt_of")), "")


def _name(provider: str | None) -> str:
    info = next((p for p in chats.get_model_catalog()["providers"] if p["id"] == provider), {})
    return str(info.get("chat_name") or info.get("name") or "En anden agent")


def keep_ids(old: list[Message], fresh: list[Message]) -> None:
    """Beskeder læst fra en samtalefil får nye navne hver gang. De samme beskeder skal beholde det navn, de havde."""
    def key(m: Message) -> tuple[Any, ...]:
        return m["role"], m.get("created_at"), str(m.get("content") or "")[:200]

    known: dict[tuple[Any, ...], list[Any]] = {}
    for m in old:
        known.setdefault(key(m), []).append(m.get("id"))
    for m in fresh:
        if ids := known.get(key(m)):
            m["id"] = ids.pop(0) or m["id"]


# --- Kontrol ---

_CHECK = """Du skal kontrollere et svar, som en anden AI har givet. Du kan ikke se eller ændre brugerens filer, så vurdér kun det, der står her.

[SPØRGSMÅLET]
{question}

[SVARET]
{answer}
{steps}
[DIN OPGAVE]
Se efter fejl, forkerte tal, forkert logik, ting der mangler, og råd der kan gøre skade. Nævn kun det, der betyder noget for brugeren.
Kan du ikke efterprøve noget vigtigt, så sig det. Find ikke på fejl for at have noget at sige.
Skriv på almindeligt, kort dansk uden fagord, der ikke er nødvendige. Første linje skal være netop ét af de to ord:
OK
OBS
Skriv OK, når svaret kan bruges, som det er, og derefter én kort sætning om hvorfor.
Skriv OBS, når noget skal rettes eller undersøges, og derefter højst fire korte punkter, der begynder med "- "."""


def _steps(answer: list[Message]) -> str:
    """Det, agenten gjorde undervejs, i korte linjer."""
    lines, room = [], _STEPS_ROOM
    for part in (p for m in answer for p in m.get("parts") or []):
        for s in part.get("steps") or []:
            line = f"- {s.get('label')}: {str(s.get('detail') or '')[:300]}{' (fejlede)' if s.get('bad') else ''}\n  {str(s.get('out') or '')[-300:]}".rstrip()
            room -= len(line)
            if room > 0:
                lines.append(line)
    return "\n[DET BLEV GJORT UNDERVEJS]\n" + "\n".join(lines) + "\n" if lines else ""


def verdict(text: str) -> dict[str, Any]:
    first, _, rest = text.strip().partition("\n")
    word = re.search(r"\b(OK|OBS)\b", first.upper())
    body = rest.strip() if word else text.strip()
    if word and not body:  # alt på én linje
        body = first[word.end():].strip(" *:.–-")
    points = [p.strip() for p in re.findall(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$", body, re.M)]
    intro = "\n".join(line for line in body.splitlines() if not re.match(r"\s*(?:[-*•]|\d+[.)])\s", line)).strip()
    ok = word.group(1) == "OK" if word else (False if points else None)
    return {"ok": ok, "text": intro[:1200], "points": [p[:600] for p in points[:6]]}


async def _someone_else(provider: str) -> dict[str, Any] | None:
    """Den agent af en anden slags, der har mest tilbage af sit forbrug. Den lokale model bruges kun, når der ikke er andre."""
    from app.usage_manager import get_usage_overview

    catalog = await asyncio.to_thread(chats.get_model_catalog)
    family = provider.split("-", 1)[0]
    others = [p for p in catalog["providers"] if p.get("connected") and p["id"] != "auto" and p["id"].split("-", 1)[0] != family]
    if not others:
        return None
    try:
        usage = await asyncio.wait_for(get_usage_overview(force_refresh=False), 6)
    except Exception:
        usage = {}
    used = {s["chat_provider"]: max(w["used_percent"] for w in s["windows"]) for s in usage.get("subscriptions", []) if s.get("windows")}
    return min(others, key=lambda p: (used.get(p["id"], 50) >= 99, p["id"] == "ollama", used.get(p["id"], 50)))


async def _run_check(chat_id: str, message_id: str, tmp: str, prompt: str, by: dict[str, Any], attachments: list[dict[str, Any]]) -> None:
    t0, answer, problem = time.time(), {}, ""
    try:
        async for chunk in chats.stream_chat_turn(tmp, prompt, provider=by["provider"], model=by["model"], effort="medium", surface="chat", attachments=attachments):
            if '"type": "done"' in chunk or '"type": "error"' in chunk:
                ev = json.loads(chunk.strip()[5:])
                answer, problem = ev.get("message") or answer, "" if ev["type"] == "done" else str(ev.get("message") or "")
        text = str(answer.get("content") or "")
        if problem or not text or text.startswith("⚠️"):
            result: dict[str, Any] = {"state": "failed", "error": problem or f"{by['name']} kunne ikke svare lige nu."}
        else:
            result = {"state": "done", **verdict(text)}
    except Exception as exc:
        result = {"state": "failed", "error": str(exc)}
    finally:
        _checks.pop(tmp, None)
        _forget(tmp)

    def save(chat: dict[str, Any]) -> dict[str, Any]:
        found = dict(chat.get("checks") or {})
        if (found.get(message_id) or {}).get("run") == tmp:  # ellers er den stoppet eller startet forfra
            found[message_id] = {**by, **result, "ms": int((time.time() - t0) * 1000)}
        return {"checks": found}

    try:
        await asyncio.to_thread(_change, chat_id, save)
    except HTTPException:
        pass  # samtalen er slettet imens


def _forget(tmp: str) -> None:
    chats.delete_chat(tmp)
    shutil.rmtree(chats.UPLOADS_DIR / tmp, ignore_errors=True)


def settle(chat: dict[str, Any]) -> dict[str, Any]:
    """En kontrol, der blev afbrudt, fordi hubben genstartede, må ikke stå og arbejde for evigt."""
    dead = {
        mid: c for mid, c in (chat.get("checks") or {}).items()
        if c.get("state") == "running" and c["run"] not in _checks and not chats.is_running(c["run"]) and time.time() - c.get("started_at", 0) > 15
    }
    if not dead or not handover.is_active():
        return chat
    for c in dead.values():
        _forget(c["run"])
    return _change(chat["id"], lambda now: {"checks": {
        mid: {**{k: v for k, v in c.items() if k != "run"}, "state": "failed", "error": "Kontrollen blev afbrudt."} if (dead.get(mid) or {}).get("run") == c.get("run", 0) else c
        for mid, c in (now.get("checks") or {}).items()
    }})


# --- Kald ---

router = APIRouter()


class PickBody(BaseModel):
    of: str
    alt: str = ""


class PointBody(BaseModel):
    message_id: str
    before: bool = False


@router.post("/api/chats/{chat_id}/pick")
def api_pick(chat_id: str, body: PickBody, _user: str = Depends(get_current_user)):
    """Vælger, hvilket af flere svar samtalen fortsætter fra. Gælder kun det seneste spørgsmål."""
    def change(chat: dict[str, Any]) -> dict[str, Any]:
        view = visible({**chat, "picks": {**(chat.get("picks") or {}), body.of: body.alt}})
        try:
            at, end = _turn(view, body.of)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        if end != len(view) or chats.is_running(chat_id):
            raise HTTPException(status_code=409, detail="Der er skrevet videre i samtalen")
        name_session(chat)
        by = next((m for m in reversed(view[at:end]) if m["role"] == "assistant"), {})
        picker = {k: by[k] for k in ("provider", "model", "effort") if by.get(k)}
        return {"messages": chat["messages"], "picks": {**(chat.get("picks") or {}), body.of: body.alt}, **picker}

    _change(chat_id, change)
    return {"ok": True}


@router.post("/api/chats/{chat_id}/branch")
def api_branch(chat_id: str, body: PointBody, _user: str = Depends(get_current_user)):
    """En ny samtale med historikken til og med en besked (eller til lige før den). Den gamle røres ikke."""
    chat = chats.load_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Samtalen findes ikke mere")
    view = _find(chat, body.message_id)[: -1 if body.before else None]
    kept = [{k: v for k, v in m.items() if k not in ("alt_of", "alt", "aside", "sid", "mid")} for m in view]
    by = next((m for m in reversed(kept) if m["role"] == "assistant" and m.get("provider") != "team"), {})
    base = re.sub(r" \(gren(?: \d+)?\)$", "", str(chat.get("title") or "Samtale"))
    taken = {c["title"] for c in chats.list_chats()}
    title = next(t for n in range(1, 1000) if (t := f"{base} (gren{f' {n}' if n > 1 else ''})") not in taken)
    new = chats.create_chat(
        title=title, cwd=chat.get("cwd"), provider=by.get("provider") or chat["provider"], model=by.get("model") or chat.get("model"),
        effort=chat.get("effort", ""), mode=chat.get("mode", ""), project_id=chat.get("project_id", ""), surface=chat.get("surface", "agent"),
    )
    ids = {m.get("id") for m in kept}
    chats.save_changes(new["id"], {
        "messages": kept, "custom_title": True, "branch_of": {"id": chat_id, "title": chat.get("title") or ""},
        "checks": {mid: c for mid, c in (chat.get("checks") or {}).items() if mid in ids and c.get("state") == "done"},
    })
    return {"id": new["id"], "title": title}


@router.post("/api/chats/{chat_id}/check")
async def api_check(chat_id: str, body: PointBody, _user: str = Depends(get_current_user)):
    """Beder en anden agent læse et svar igennem. Den får kun teksten og kan ikke røre noget."""
    chat = await asyncio.to_thread(chats.load_chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Samtalen findes ikke mere")
    view = _find(chat, body.message_id)
    asked = next((i for i in range(len(view) - 1, -1, -1) if view[i]["role"] == "user"), -1)
    answer, question = view[asked + 1:], view[asked] if asked >= 0 else {}
    if not _said(answer):
        raise HTTPException(status_code=400, detail="Der er ikke noget svar at kontrollere")
    other = await _someone_else(str(answer[-1].get("provider") or chat.get("provider")))
    if not other:
        raise HTTPException(status_code=409, detail="Der er ingen anden agent at spørge. Log ind på en mere under Konti og login.")
    by = {"provider": other["id"], "model": other.get("default_model") or "", "name": other.get("chat_name") or other["name"]}
    if (running := (chat.get("checks") or {}).get(body.message_id)) and running.get("state") == "running":
        return {"ok": True}
    tmp = chats.create_chat(title="Kontrol", cwd=chat.get("cwd"), provider=by["provider"], model=by["model"], mode="plan", surface="chat")["id"]
    chats.save_changes(tmp, {"no_app": True, "sync_hidden": True})
    prompt = _CHECK.format(question=str(question.get("content") or "")[:_ANSWER_ROOM], answer=_said(answer)[:_ANSWER_ROOM], steps=_steps(answer))
    files = await asyncio.to_thread(_lend, question.get("attachments") or [], chats.UPLOADS_DIR / tmp)
    _change(chat_id, lambda now: {"checks": {**(now.get("checks") or {}), body.message_id: {**by, "state": "running", "run": tmp, "started_at": int(time.time())}}})
    _checks[tmp] = asyncio.create_task(_run_check(chat_id, body.message_id, tmp, prompt, by, files))
    return {"ok": True}


def _lend(attachments: list[dict[str, Any]], folder: Path) -> list[dict[str, Any]]:
    """Kontrollen må kun læse i sin egen mappe, så filerne fra spørgsmålet kopieres derover."""
    out = []
    for a in attachments:
        src = Path(str(a.get("path") or "")).resolve()
        if chats.UPLOADS_DIR.resolve() in src.parents and src.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            out.append({**a, "path": shutil.copy(src, folder / src.name)})
    return out


@router.delete("/api/chats/{chat_id}/check/{message_id}")
async def api_check_remove(chat_id: str, message_id: str, _user: str = Depends(get_current_user)):
    """Stopper en kontrol eller fjerner vurderingen igen."""
    gone: dict[str, Any] = {}

    def change(chat: dict[str, Any]) -> dict[str, Any]:
        found = dict(chat.get("checks") or {})
        gone.update(found.pop(message_id, None) or {})
        return {"checks": found}

    _change(chat_id, change)
    if gone.get("state") == "running":
        await chats.cancel_and_wait(gone["run"])
    return {"ok": True}
