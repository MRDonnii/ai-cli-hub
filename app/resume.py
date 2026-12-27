"""Arbejde, som hubben selv kom til at afbryde, fortsætter af sig selv. Kun brugeren stopper noget.

`resume` i en samtale er en fortsættelse, der venter. Den skrives, når hubben lukker midt i et svar, når der ligger en kladde fra
et nedbrud, og når agentens program går ned. Køen (waiting.py) sætter den i gang, før den sender andet i samtalen.
På samme måde går en opgave videre til en større model, når Smart har valgt en lille, og den ikke fandt ud af det (smart.py).
`behind` er de agenter, Claude har i baggrunden lige nu (claude_live.py). Står det der, når hubben starter, blev de afbrudt.
"""
from __future__ import annotations

import asyncio
import os
import secrets
import signal
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

from app import chat_manager as chats
from app import accounts, afvist, branch, claude_live, handover, programs, push, smart

MAX_TRIES = 2  # i træk for samme spørgsmål. Er det selve arbejdet, der vælter hubben, skal det ikke blive ved
MAX_AGE = 12 * 3600
ORPHAN_S = 600
PULSE = chats.DATA_DIR / "puls"  # rettes, så længe hubben kører. Filens tid er derfor det sidste, der vides fra før et nedbrud
SHOWN = {
    "restart": "Hubben blev genstartet. Arbejdet fortsætter.",
    "crash": "Agenten stoppede uventet. Arbejdet fortsætter.",
}
LOST = "*Arbejdet i baggrunden stoppede, før det var færdigt.*"
_WHY = {
    "restart": "Hubben, du kører i, blev genstartet, mens du arbejdede.",
    "crash": "Det program, du kører i, stoppede uventet, mens du arbejdede.",
}
_beat = 0.0
_orphans: dict[tuple[int, str], float] = {}


def beat() -> None:
    global _beat
    if time.monotonic() - _beat > 20 or not _beat:
        PULSE.touch()
        _beat = time.monotonic()


def last_seen(path: Path | None = None) -> float:
    for p in (PULSE, path):
        try:
            if p:
                return p.stat().st_mtime
        except OSError:
            pass
    return time.time()


def plan(how: dict[str, Any] | None, why: str, answer: str = "", at: float = 0) -> dict[str, Any] | None:
    """Fortsættelsen af et svar. None, når det ikke skal eller må fortsætte af sig selv."""
    if not how or how["tries"] >= MAX_TRIES or (why == "crash" and how.get("crashed")):
        return None
    return {**how, "why": why, "answer": answer, "at": int(at or time.time())}


def refused(text: str) -> bool:
    """Forbruget er brugt op, der skal logges ind eller lignende. Det hjælper ikke at prøve igen."""
    return bool(afvist.reason(text))


def session_saved(provider: str, sid: str) -> bool:
    if accounts.is_claude(provider):
        path = claude_live._transcript(claude_live._config(chats._claude_env(provider, dict(os.environ))), sid)
        try:  # filen kan være begyndt, uden at der står noget af samtalen i den
            with path.open("rb") if path else open(os.devnull, "rb") as f:
                return any(b'"type":"user"' in line or b'"type":"assistant"' in line for line in f)
        except OSError:
            return False
    if accounts.is_codex(provider):
        return any(p for h in (accounts.home(provider), accounts.guest_home(provider)) for p in h.glob(f"sessions/**/*{sid}*"))
    return True


def process(pid: int) -> list[Any]:
    return [pid, claude_live._start_ticks(pid)]


def _still_there(rec: dict[str, Any]) -> bool:
    """Går hubben ned alene, kan agentens program leve lidt endnu. To må ikke arbejde på det samme."""
    pid, ticks = rec.get("pid") or (0, "")
    key = (pid, ticks)
    if not ticks or claude_live._start_ticks(pid) != ticks or any(live.proc and live.proc.pid == pid for live in list(claude_live._live.values())):
        _orphans.pop(key, None)
        return False  # er det hubbens egen, holder claude_live styr på den
    now = time.monotonic()
    since = _orphans.setdefault(key, now)
    age = now - since
    if age > ORPHAN_S + 15:  # nægtede at stoppe på SIGTERM -> eskalér til SIGKILL
        programs.send(programs.family(pid), signal.SIGKILL)
    elif age > ORPHAN_S:  # ingen kan høre, hvad det siger, så det kan ikke blive færdigt
        programs.send(programs.family(pid), signal.SIGTERM)
    if len(_orphans) > 100:
        for old_key in sorted(_orphans, key=lambda k: _orphans[k])[:50]:
            _orphans.pop(old_key, None)
    return True


def state(chat: dict[str, Any], busy: bool) -> str:
    """"go", "wait" eller "no", når arbejdet ikke længere kan eller skal fortsætte."""
    rec = chat["resume"]
    if chat.get("deleted") or time.time() - rec["at"] > MAX_AGE:
        return "no"
    if who := rec.get("guest", chat.get("guest")):
        from app import guests

        if not guests.still_in(who):
            return "no"
    of, alt = rec["of"], (rec.get("marks") or {}).get("alt") or ""
    asked = next((m for m in chat["messages"] if m.get("id") == of), None)
    if not asked or (chat.get("picks") or {}).get(asked.get("alt_of") or of, "") != alt:
        return "no"
    if any(m["role"] == "user" and m is not asked and not m.get("alt_of") and (m.get("created_at") or 0) > max(rec["at"], asked.get("created_at") or 0) for m in chat["messages"]):
        return "no"  # der er skrevet videre i appen imens
    return "wait" if busy or _still_there(rec) else "go"


def drop(chat_id: str, failed: bool = False) -> None:
    """Fortsætter ikke alligevel. Samtalen står, som den gør efter et afbrudt svar."""
    with chats.CHAT_LOCK:
        rec = (chats.load_chat(chat_id) or {}).get("resume")
        if rec:
            chats.save_changes(chat_id, {"resume": None})
    if rec:
        from app import scheduler_manager

        if rec["why"] == "smart":  # svaret fra den lille model er helt og bliver stående
            scheduler_manager.gave_up(chat_id, "OK")
            if failed:
                _not_bigger(chat_id, rec)
            return
        scheduler_manager.gave_up(chat_id)
        if failed and not rec["answer"]:
            lost(chat_id, rec)
        elif failed:
            push.mark(chat_id, failed=True)


def _not_bigger(chat_id: str, rec: dict[str, Any]) -> None:
    """Den store model kom ikke i gang alligevel. Brugeren har ikke fået at vide, at det første svar er klart, så det sker nu."""
    with chats.CHAT_LOCK:
        chat = chats.load_chat(chat_id) or {}
        answer = next((m for m in chat.get("messages") or [] if m.get("id") == rec["answer"]), None)
        if not answer:
            return
        add_line(answer, smart.line(rec["smart"]["by"]))
        chats.save_changes(chat_id, {"messages": chat["messages"], "rev": int(chat.get("rev") or 0) + 1})
    if not chat.get("guest"):
        push.answer_done(chat_id, str(chat.get("title") or ""), answer)


def add_line(answer: dict[str, Any], words: str, **marks: Any) -> None:
    """En linje fra hubben selv under et svar."""
    answer["content"] = f"{answer.get('content') or ''}\n\n*{words}*".strip()
    answer["parts"] = [*(answer.get("parts") or []), {"t": "text", "text": f"\n\n*{words}*", "quiet": True, **marks}]


def lost(chat_id: str, how: dict[str, Any]) -> None:
    """Arbejde i baggrunden, der stoppede og ikke fortsætter af sig selv. Det skal kunne ses, og man skal kunne trykke Fortsæt."""
    with chats.CHAT_LOCK:
        chat = chats.load_chat(chat_id) or {}
        if chat.get("behind"):
            chats.save_changes(chat_id, {"behind": None})
        if not chat or chat.get("deleted"):
            return
        last = chat["messages"][-1] if chat["messages"] else {}
        if not (last.get("interrupted") or last.get("failed")):  # ellers står det der allerede
            now = int(time.time())
            branch.place(chat["messages"], {
                "id": secrets.token_hex(4), "role": "assistant", "content": LOST, "parts": [{"t": "text", "text": LOST}], "provider": how["provider"], "model": how["model"],
                "surface": how["surface"], "created_at": now, "interrupted": True, **(how.get("marks") or {}),
            })
            chats.save_changes(chat_id, {"messages": chat["messages"], "updated_at": now})
    push.mark(chat_id, failed=True)


def collect() -> None:
    """Når en udgave tager over: agenter i baggrunden, som ingen Claude længere har."""
    for row in chats._list_rows():
        cid = row["id"]
        if not row["behind"] or chats.is_running(cid) or claude_live.live_of(cid) or cid in handover.behind():
            continue
        with chats.CHAT_LOCK:
            chat = chats.load_chat(cid) or {}
            if behind := chat.get("behind"):
                again = chat.get("resume") or plan(behind, "restart", at=last_seen())
                if again:
                    chats.save_changes(cid, {"behind": None, "resume": again})
                else:
                    lost(cid, behind)


def announce(messages: list[dict[str, Any]], rec: dict[str, Any]) -> None:
    """Skriver under det halve svar, at arbejdet fortsætter. Det nye svar står lige efter og vises som det samme."""
    bigger = rec["why"] == "smart"
    line = {"t": "text", "text": f"\n\n*{rec['smart']['line'] if bigger else SHOWN[rec['why']]}*", "quiet": True, **({"smart": True} if bigger else {})}
    half = next((m for m in messages if m.get("id") == rec["answer"]), None) if rec["answer"] else None
    if half and bigger:
        add_line(half, rec["smart"]["line"], smart=True)
        return
    if half:
        half.pop("interrupted", None)
        half["content"] = str(half["content"]).replace(chats.CUT_OFF, line["text"].strip())
        parts = [{**p, "text": p["text"].replace(chats.CUT_OFF, "").rstrip()} if p.get("t") == "text" else p for p in half.get("parts") or []]
        half["parts"] = [*(p for p in parts if p.get("t") != "text" or p["text"]), line]
        return
    branch.place(messages, {
        "id": secrets.token_hex(4), "role": "assistant", "content": line["text"].strip(), "parts": [line], "provider": rec["provider"], "model": rec["model"],
        "surface": rec["surface"], "created_at": int(time.time()), **(rec.get("marks") or {}),
    })


def tell_agent(rec: dict[str, Any], asked: dict[str, Any]) -> str:
    """Beskeden til agenten. Spørgsmålet er med, for det er ikke sikkert, at det nåede frem til den session, der fortsættes."""
    files = [f"- {a.get('name')}: {a.get('path')}" for a in asked.get("attachments") or []]
    said = str(asked.get("content") or "").strip()
    return "\n\n".join(filter(None, (
        f"{_WHY[rec['why']]} Agenter og kommandoer, du havde i gang, også i baggrunden, er stoppet.",
        f"Brugerens besked, du var i gang med:\n<<<\n{said}\n>>>",
        "Vedhæftede filer:\n" + "\n".join(files) if files else "",
        str(rec.get("note") or ""),
        "Fortsæt nu arbejdet af dig selv, til det er færdigt. Se først efter, hvad der allerede er gjort (filer, git, beskeder, systemer), og gør ikke noget to gange. "
        "Sæt kun de agenter i gang igen, hvis arbejde mangler. Er alt allerede gjort, så giv det endelige svar. Brugeren kan se, at arbejdet blev afbrudt, så det behøver du ikke forklare.",
    )))


def stream(chat_id: str, rec: dict[str, Any]) -> AsyncGenerator[str, None]:
    messages = (chats.load_chat(chat_id) or {}).get("messages", [])
    asked = next((m for m in messages if m.get("id") == rec["of"]), {})
    if rec["why"] == "smart":
        answer = next((m for m in messages if m.get("id") == rec["answer"]), {})
        note = smart.tell(rec, asked, answer, branch._steps([answer]))
    else:
        note = tell_agent(rec, asked)
    files = (asked.get("attachments") or []) if rec["why"] == "smart" else []  # det kan være en anden konto, der ikke har set dem
    return chats.stream_chat_turn(
        chat_id, "", provider=rec["provider"], model=rec["model"], effort=rec["effort"], mode=rec["mode"], surface=rec["surface"],
        cwd=rec["cwd"], only_cwd=True, skill_ids=[s["id"] for s in asked.get("skills") or [] if s.get("id")], note=note, attachments=files, spoken=bool(rec.get("spoken")), resume=rec,
    )


async def run(chat_id: str, rec: dict[str, Any]) -> None:
    from app import history_manager, scheduler_manager

    chat = chats.load_chat(chat_id) or {}
    if chat.get("imported_uid"):  # hubben kan mangle det, der er skrevet i appen imens
        chat = await asyncio.to_thread(history_manager.sync_chat_from_disk, chat)
        if chat.get("resume") and state(chat, False) == "no":
            return drop(chat_id)
    again = stream(chat_id, rec)
    try:
        if task := scheduler_manager.waiting_for(chat_id):  # en planlagt opgave skal også vide, hvordan det gik
            return await scheduler_manager.carry_on(task, chat_id, again)
        async for _ in again:
            pass
    finally:
        # Gik den slet ikke i gang, må den ikke prøves igen og igen. Er hubben ved at genstarte, venter den til bagefter.
        now = chats.load_chat(chat_id) or {}
        if now.get("resume") == rec and not handover.resting() and not chats.is_running(chat_id):
            drop(chat_id, failed=True)
