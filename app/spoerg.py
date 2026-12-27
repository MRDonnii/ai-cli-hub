"""Spørgsmål til brugeren: valg, planer og tilladelser fra Claude, og spørgsmål som de andre agenter skriver i svaret.

Claude venter, til der er svaret, uanset hvor lang tid det tager. Det første svar vinder, også når det kommer fra Claude-appen.
Det, der venter, ligger i hukommelsen hos den udgave af hubben, der har svaret i gang, for uden den er der ingen at svare.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import flow, push, sprog
from app.auth import get_current_user

router = APIRouter()
WAIT = "Venter på dit svar"
Ask = dict[str, Any]
_open: dict[str, list[Ask]] = {}  # det, der venter i hver samtale, det ældste først
_told: dict[str, dict[str, Any]] = {}  # hvad der blev svaret på et trin, til Claude selv melder det færdigt
_told_chat: dict[str, str] = {}  # step -> chat_id, så drop() kan rydde op efter chatten

# Til dem, der ikke har værktøjet til at spørge. Siden viser blokken som den samme boks.
HINT = (
    "Mangler du et valg fra brugeren, som du ikke selv kan træffe, så slut svaret med én kodeblok med sproget spoerg:\n"
    '```spoerg\n{"questions":[{"question":"Hele spørgsmålet?","header":"Emne","multiSelect":false,"options":[{"label":"Kort valg","description":"Hvad det betyder"}]}]}\n```\n'
    "Højst 4 spørgsmål med 2-4 valg. Brugeren ser det som knapper, kan altid skrive sit eget svar og svarer i næste besked. "
    "Skriv ikke spørgsmålene i teksten også. Spørg kun, når det er nødvendigt."
)


# --- Tilstanden: hvad Claude må uden at spørge ---

_MODES = {"bypassPermissions": "auto", "acceptEdits": "accept-edits", "plan": "plan", "default": "manual"}
_FREE = "--dangerously-skip-permissions"


def flags(mode: str) -> list[str]:
    return [_FREE] if mode == "auto" else ["--permission-mode", {v: k for k, v in _MODES.items()}.get(mode, "default")]


def mode_of(args: list[str]) -> str:
    if _FREE in args:
        return "auto"
    at = args.index("--permission-mode") + 1 if "--permission-mode" in args else 0
    return _MODES.get(args[at], "manual") if at else "manual"


def live_flags(args: list[str]) -> list[str]:
    """Uden dette har Claude ikke værktøjet til at spørge. Almindelig chat har ingen adgang til filer, og en gæst må ikke kunne give den."""
    return [] if "--safe-mode" in args or "--permission-prompt-tool" in args else ["--permission-prompt-tool", "stdio"]


def set_mode(live: Any, mode: str) -> None:
    """Hubbens egen indstilling følger med, når der skiftes midt i et svar."""
    from app.chat_manager import CHAT_LOCK, load_chat, save_changes

    old = mode_of(live.args)
    if old == mode or "--safe-mode" in live.args:
        return
    now = _FREE if old == "auto" else "--permission-mode"
    # Er Claude startet uden nogen af delene, er der ikke noget at tage ud
    at, many = (live.args.index(now), len(flags(old))) if now in live.args else (1, 0)
    live.args = [*live.args[:at], *flags(mode), *live.args[at + many:]]
    with CHAT_LOCK:
        chat = load_chat(live.chat_id)
        if chat:
            app = {"app": {**chat["app"], "args": live.args}} if chat.get("app") else {}
            save_changes(live.chat_id, {"mode": mode, **before_plan(old, mode), **app})
    _tell(live.chat_id)


def _name(live: Any, mode: str) -> str:
    """Tilstanden med Claudes eget navn. Er den startet uden fri adgang, kan den ikke få den nu. Så siger hubben selv ja, når den spørger."""
    if mode == "auto":
        return "bypassPermissions" if live.free else "acceptEdits"
    return flags(mode)[-1]


def choose(chat_id: str, mode: str) -> None:
    """Tilstanden blev skiftet på siden. Er Claude i gang, gælder det med det samme og også det, den allerede venter på lov til."""
    from app import claude_live

    live = claude_live.live_of(chat_id)
    if not live or "--safe-mode" in live.args or mode_of(live.args) == mode or (live.idle.is_set() and not _open.get(chat_id)):
        return  # ellers følger det med den næste besked
    set_mode(live, mode)
    live.ask("tilstand", {"subtype": "set_permission_mode", "mode": _name(live, mode)})
    for ask in list(_open.get(chat_id) or ()):
        if ask["kind"] == "plan" and mode != "plan":
            ask["next"] = mode
        elif ask["kind"] == "tool" and mode == "auto":
            _close(chat_id, ask["id"])
            _reply(live, ask["id"], {"behavior": "allow", "updatedInput": ask["_input"]})
    _tell(chat_id)


def before_plan(old: str, new: str) -> dict[str, str]:
    """Går man over til at planlægge, huskes det, man kom fra. Der fortsættes, når planen er godkendt."""
    return {"mode_before": old} if new == "plan" != old else {}


def mode_seen(live: Any, name: str) -> None:
    """Claude melder selv sin tilstand, også når den blev skiftet i Claude-appen."""
    mode = _MODES.get(name)
    if not mode or (mode == "accept-edits" and mode_of(live.args) == "auto"):  # her siger hubben selv ja til resten
        return
    set_mode(live, mode)


# --- Det, Claude spørger om ---

def heard(live: Any, ev: dict[str, Any]) -> None:
    key = str(ev.get("request_id") or "")
    if ev.get("type") == "control_cancel_request":  # der er svaret i appen, eller svaret blev stoppet
        _close(live.chat_id, key)
        return
    req = ev.get("request") or {}
    given = req.get("input") if isinstance(req.get("input"), dict) else {}
    if req.get("subtype") != "can_use_tool":
        live._send({"type": "control_response", "response": {"subtype": "error", "request_id": key, "error": "Not supported"}})
        return
    tool = str(req.get("tool_name") or "")
    ask: Ask = {"id": key, "at": int(time.time()), "helper": bool(req.get("agent_id")), "_live": live, "_req": req, "_input": given}
    if tool == "AskUserQuestion" and (found := questions(given)):
        ask |= {"kind": "question", "questions": found}
    elif tool == "ExitPlanMode":
        ask |= {"kind": "plan", "plan": str(given.get("plan") or "")[:60_000], "next": _after(live)}
    elif tool == "AskUserQuestion" or mode_of(live.args) == "auto":
        _reply(live, key, {"behavior": "allow", "updatedInput": given})
        return
    else:
        ask |= {"kind": "tool", **_wants(tool, given, req)}
    in_app = bool(live.current) and live.current not in live.mine
    if live.alone and not in_app:
        _nobody(live, ask)
        return
    _open.setdefault(live.chat_id, []).append(ask)
    if not ask["helper"]:  # Claude kan selv være gået i gang efter svaret. Den er ikke færdig, før der er svaret
        live.idle.clear()
    _tell(live.chat_id)
    if not in_app:  # er der skrevet i appen, siger den selv til
        _notify(live.chat_id, brief(ask))


def planned(chat_id: str) -> bool:
    return chat_id in push.planned_chats


def _nobody(live: Any, ask: Ask) -> None:
    """En planlagt opgave venter ikke på svar, for så ville de næste gange blive sprunget over. Spørgsmålet kommer med i svaret i stedet."""
    step, kind = str(ask["_req"].get("tool_use_id") or ""), ask["kind"]
    if kind == "question":
        _told[step] = {"qa": [{"q": q["question"], "a": "Ingen svarede, for det er en planlagt opgave"} for q in ask["questions"]]}
        _told_chat[step] = live.chat_id
        what = "Choose the safest option yourself and carry on. If you cannot, stop and end your answer with the question."
    elif kind == "plan":
        _told[step] = {"plan": ask["plan"][:20_000], "qa": [{"q": "Planen er ikke godkendt endnu", "a": ""}]}
        _told_chat[step] = live.chat_id
        what = "The plan is not approved. Write it in your answer and stop."
    else:
        what = "This is not allowed. Find another way, or say in your answer what you need permission for."
    _reply(live, ask["id"], {"behavior": "deny", "message": f"This is a scheduled task, and nobody is there to answer. {what}"})


def _after(live: Any) -> str:
    from app.chat_manager import load_chat

    now = mode_of(live.args)
    return now if now != "plan" else (load_chat(live.chat_id) or {}).get("mode_before") or "accept-edits"


def questions(data: Any) -> list[dict[str, Any]]:
    """Spørgsmålene på en form, siden kan stole på. Tom, når det ikke er spørgsmål."""
    out = []
    try:
        for q in data["questions"][:6]:
            options = [{k: str(o.get(k) or "")[:n] for k, n in (("label", 200), ("description", 600), ("preview", 6000)) if o.get(k)} for o in q.get("options") or []]
            if not str(q["question"]).strip():
                return []
            out.append({"question": str(q["question"])[:1500], "header": str(q.get("header") or "")[:40], "multi": bool(q.get("multiSelect")), "options": [o for o in options if o.get("label")][:12]})
    except (KeyError, TypeError, AttributeError):
        return []
    return out


_WANTS = {"command": "køre en kommando", "read": "læse en fil", "edit": "rette en fil", "search": "søge i dine filer", "web": "hente noget fra nettet", "agent": "sætte en hjælper i gang"}


def _shown(text: str, most: int = 60_000) -> str:
    """Der siges ja til det hele, så det skal kunne ses, og ellers skal det siges, at der er mere."""
    return text if len(text) <= most else f"{text[:most]}\n… Der er {len(text) - most} tegn mere, som der ikke er plads til her"


def _wants(tool: str, given: dict[str, Any], req: dict[str, Any]) -> dict[str, Any]:
    step = flow.step(tool, given)
    kind = step["kind"]
    lines = given.get("command") or given.get("url") or given.get("query") or ""
    if kind in ("edit", "read"):
        lines = str(given.get("file_path") or given.get("notebook_path") or given.get("path") or "")
        if "old_string" in given:
            lines += "\n\n" + "\n".join([*(f"- {x}" for x in str(given["old_string"]).splitlines()), *(f"+ {x}" for x in str(given.get("new_string") or "").splitlines())])
        elif "content" in given:
            lines += f"\n\n{given['content']}"
    if not lines and given:
        lines = "\n".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in given.items())
    text = str(lines)
    said = str(req.get("description") or given.get("description") or "")
    changes, scope = _always(tool, given, req)
    return {
        "title": _WANTS.get(kind) or f"bruge {flow.tool_name(tool)}", "tool": kind, "said": said[:300] if said != text else "", "detail": _shown(text),
        "always": _shown(scope, 4000), "_always": changes,
    }


def _named(tool: str) -> str:
    """Det, der siges ja til, skal hedde præcis det, det er."""
    return flow.tool_name(tool) if flow.kind_of(tool) == "tool" else flow.step(tool, {})["label"]


def _always(tool: str, given: dict[str, Any], req: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Det, Claude selv foreslår at huske. Det gælder kun denne samtale og bliver aldrig gemt i projektets egne regler."""
    offered = [{**s, "destination": "session"} for s in req.get("permission_suggestions") or [] if isinstance(s, dict)]
    rules = [s for s in offered if s.get("type") == "addRules" and s.get("behavior") == "allow"]
    if not rules and (free := [s for s in offered if s.get("type") == "setMode" and s.get("mode") == "acceptEdits"]):
        return [*free, *(s for s in offered if s.get("type") == "addDirectories")], "alle rettelser i filer"
    if not rules:
        rule = {"toolName": tool, **({"ruleContent": str(given["command"])} if given.get("command") else {})}
        rules = [{"type": "addRules", "rules": [rule], "behavior": "allow", "destination": "session"}]
    names = [str(r.get("ruleContent") or _named(str(r.get("toolName")))) for s in rules for r in s.get("rules") or [] if isinstance(r, dict)]
    return [*rules, *(s for s in offered if s.get("type") == "addDirectories")], ", ".join(names)


def _reply(live: Any, key: str, answer: dict[str, Any]) -> None:
    live._send({"type": "control_response", "response": {"subtype": "success", "request_id": key, "response": answer}})


# --- Hvad der venter ---

def view(chat_id: str) -> list[Ask]:
    """Det, siden skal bruge for at vise boksene."""
    return [{k: v for k, v in a.items() if k[0] != "_"} for a in list(_open.get(chat_id) or ())]


def brief(ask: Ask) -> str:
    if ask["kind"] == "question":
        return " ".join(ask["questions"][0]["question"].split())[:160]
    return sprog.pick("Planen er klar", "The plan is ready") if ask["kind"] == "plan" else f"{sprog.pick('Må jeg', 'May I')} {sprog.known(ask['title'])}?"


def waiting(chat_id: str) -> dict[str, str] | None:
    """Kort til listerne. ids er med, så en åben side kan se, at der er kommet noget nyt."""
    asks = list(_open.get(chat_id) or ())
    return {"ids": ",".join(a["id"] for a in asks), "text": brief(asks[0])} if asks else None


def waiting_chats() -> list[str]:
    return [cid for cid, asks in list(_open.items()) if asks]


def _tell(chat_id: str) -> None:
    from app import chat_manager as chats

    asks = view(chat_id)
    if run := chats._ACTIVE_RUNS.get(chat_id):
        run["asks"], was = asks, run.get("asks")
        if asks or was:
            run["status"] = WAIT if asks else "Tænker..."
        chats._tell(chat_id, {"type": "asks", "chat": chat_id, "asks": asks, "mode": _mode(chat_id), "status": run["status"]})


def _mode(chat_id: str) -> str:
    from app.chat_manager import load_chat
    return str((load_chat(chat_id) or {}).get("mode") or "auto")


def _notify(chat_id: str, text: str) -> None:
    from app.chat_manager import load_chat

    chat = load_chat(chat_id) or {}
    if not chat.get("guest") and not chat.get("sync_hidden"):
        push.answer_done(chat_id, str(chat.get("title") or ""), {"content": text, "parts": [{"t": "work", "steps": [{"kind": "ask"}]}], "created_at": int(time.time())})


def _close(chat_id: str, key: str) -> Ask | None:
    asks = _open.get(chat_id) or []
    hit = next((a for a in asks if a["id"] == key), None)
    if hit:
        asks.remove(hit)
        if not asks:
            _open.pop(chat_id, None)
            push.forget(chat_id)
        _tell(chat_id)
    return hit


def drop(live: Any) -> None:
    """Claude er stoppet, så ingen venter på svaret længere."""
    for ask in [a for a in _open.get(live.chat_id) or () if a["_live"] is live]:
        _close(live.chat_id, ask["id"])
    for step in [s for s, cid in list(_told_chat.items()) if cid == live.chat_id]:
        _told_chat.pop(step, None)
        _told.pop(step, None)


# --- Svaret ---

class Answer(BaseModel):
    id: str
    action: str  # answer, skip, approve, plan, allow, always, deny eller text
    answers: list[str] = []
    text: str = ""
    mode: str = ""


def answer(chat_id: str, body: Answer) -> None:
    ask = next((a for a in _open.get(chat_id) or () if a["id"] == body.id), None)
    if not ask:
        raise LookupError("Der er allerede svaret")
    live, given, text, kind = ask["_live"], ask["_input"], body.text.strip()[:20_000], ask["kind"]
    act = body.action
    if act == "text":  # en almindelig besked, mens boksen var åben
        if not text:
            raise ValueError("Skriv et svar først")
        act = {"question": "answer", "plan": "plan", "tool": "deny"}[kind]
    if act not in {"question": ("answer", "skip"), "plan": ("approve", "plan"), "tool": ("allow", "always", "deny")}[kind]:
        raise ValueError("Det kan der ikke svares her")
    step = str(ask["_req"].get("tool_use_id") or "")
    if kind == "question":
        said = [a.strip()[:20_000] for a in body.answers] if act == "answer" else []
        if text:
            said = [*said, *[""] * (len(ask["questions"]) - len(said))]
            said[next((i for i, a in enumerate(said) if not a), 0)] = text
        if act == "answer" and not any(said):
            raise ValueError("Vælg et svar først")
        # Nøglen skal være spørgsmålet, præcis som Claude skrev det
        reply = {"behavior": "allow", "updatedInput": {**given, "answers": {q["question"]: a for q, a in zip(given["questions"], said) if a}}}
    elif act == "approve":
        mode = body.mode if body.mode in ("auto", "accept-edits", "manual") else ask["next"]
        set_mode(live, mode)
        reply = {"behavior": "allow", "updatedInput": given, "updatedPermissions": [{"type": "setMode", "mode": _name(live, mode), "destination": "session"}]}
    elif act == "plan":
        _told[step] = {"plan": ask["plan"][:20_000], "qa": [{"q": "Planen skal rettes", "a": text}]}
        _told_chat[step] = chat_id
        reply = {"behavior": "deny", "message": f"The user wants to keep planning and did not approve the plan. Their feedback:\n{text}" if text else "The user wants to keep planning. Improve the plan, and ask what is missing if you are unsure."}
    elif act == "deny":
        reply = {"behavior": "deny", "message": f"The user said no to this. Their reason or answer:\n{text}" if text else "The user said no to this. Find another way, or ask."}
    else:
        reply = {"behavior": "allow", "updatedInput": given, **({"updatedPermissions": ask["_always"]} if act == "always" else {})}
    _close(chat_id, body.id)
    _reply(live, body.id, reply)


def told(ev: dict[str, Any], step: str) -> dict[str, Any]:
    """Spørgsmål og svar til samtalen, når et trin er færdigt. Det er Claudes egen melding, så svar fra appen er også med."""
    _told_chat.pop(step, None)
    mine = _told.pop(step, None)
    found = ev.get("tool_use_result") or ev.get("toolUseResult")
    if mine or not isinstance(found, dict):
        return mine or {}
    if isinstance(found.get("answers"), dict) and (asked := questions(found)):
        given = {str(k)[:1500]: str(v) for k, v in found["answers"].items()}
        return {"qa": [{"q": q["question"], "a": given.get(q["question"], "")[:4000]} for q in asked]}
    if found.get("plan") and "isAgent" in found:
        return {"plan": str(found["plan"])[:20_000], "qa": [{"q": "Planen er godkendt", "a": ""}]}
    return {}


# --- Spørgsmål, der står som en blok i selve svaret ---

_BLOCK = re.compile(r"^[ \t]*`{3,}[ \t]*spoerg[ \t]*\n(.*?)^[ \t]*`{3,}[ \t]*$", re.S | re.M | re.I)


def in_text(content: str) -> str:
    """Det første spørgsmål i den sidste blok, eller ingenting."""
    if "spoerg" not in content:
        return ""
    for raw in reversed(_BLOCK.findall(content)):
        try:
            found = questions(json.loads(raw))
        except ValueError:
            continue
        if found:
            return " ".join(found[0]["question"].split())[:160]
    return ""


# Ligger under samtalen, så svaret når frem til den udgave af hubben, der venter på det.
@router.get("/api/chats/{chat_id}/ask")
def api_asks(chat_id: str, _user: str = Depends(get_current_user)):
    return {"asks": view(chat_id), "mode": _mode(chat_id)}


@router.post("/api/chats/{chat_id}/ask")
async def api_answer(chat_id: str, body: Answer, _user: str = Depends(get_current_user)):
    try:
        answer(chat_id, body)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"asks": view(chat_id), "mode": _mode(chat_id)}
