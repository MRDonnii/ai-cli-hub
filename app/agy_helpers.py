"""Geminis egne hjælpere. agy melder dem ikke i sit svar, men skriver dem ned i samtalens mappe: hvem de er, og hvert trin, de tager.

Der læses kun i filerne, så listen også virker for et svar, en ældre udgave af hubben stadig har i gang.
"""
from __future__ import annotations

import json
import re
import signal
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from app import accounts, flow, programs

MOST = 24
MAX_DEPTH = 3
CACHE_MAX = 250
RECENT_STEPS = 3
TAIL = 262_144  # så langt tilbage i filen ledes der efter en forklaring
SLACK_S = 5  # filen kan være skrevet lige inden, hubben noterede, at svaret var begyndt

_lock = threading.Lock()
_read: OrderedDict[Path, tuple[tuple[int, int, int], dict[str, Any]]] = OrderedDict()


def _brain(provider: str) -> Path:
    return accounts.home(provider) / "antigravity-cli" / "brain"


def _plain(value: Any) -> Any:
    """agy gemmer hvert argument som JSON i en tekst."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _step(call: dict[str, Any]) -> dict[str, Any]:
    args = {k: _plain(v) for k, v in (call.get("args") or {}).items()}
    step = flow.step(str(call.get("name") or ""), args)
    said = str(args.get("toolSummary") or "")
    return {"kind": step["kind"], "label": said[:flow.LABEL] or flow.words(step)}


def said(provider: str, session: str, command: Any) -> str:
    """Geminis egen forklaring på den kommando, den lige er gået i gang med. Den nyeste med samme kommando gælder."""
    if not command or not re.fullmatch(r"[\w-]{6,64}", session or ""):
        return ""
    try:
        with (_brain(provider) / session / ".system_generated" / "logs" / "transcript.jsonl").open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - TAIL))
            lines = f.read().splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        if b"toolSummary" not in line:
            continue
        try:
            calls = json.loads(line).get("tool_calls") or []
        except (ValueError, AttributeError):  # den første linje er skåret over, og den sidste kan være halvt skrevet
            continue
        for call in reversed(calls):
            args = {k: _plain(v) for k, v in (call.get("args") or {}).items()} if isinstance(call, dict) else {}
            if str(args.get("CommandLine") or "").strip() == str(command).strip():
                return " ".join(str(args.get("toolSummary") or "").split())[:flow.LABEL]
    return ""


def _plan(calls: list[dict[str, Any]]) -> str:
    """»trin 2 af 4«, når hjælperen har lavet en plan."""
    for call in reversed(calls):
        if call.get("name") == "update_steps":
            steps = _plain((call.get("args") or {}).get("steps"))
            if isinstance(steps, list) and steps:
                done = sum(1 for s in steps if isinstance(s, dict) and s.get("status") == "completed")
                return f"{done} af {len(steps)} punkter klar"
    return ""


def _progress(log: Path) -> dict[str, Any]:
    st = log.stat()
    mark = (st.st_mtime_ns, st.st_size, st.st_ino)
    with _lock:
        kept = _read.get(log)
        if kept and kept[0] == mark:
            _read.move_to_end(log)
            return kept[1]["out"]
        prev = kept[1] if kept else None

    if prev and prev["ino"] == st.st_ino and st.st_size >= prev["offset"]:
        offset = int(prev["offset"])
        model = str(prev["model"])
        steps = int(prev["count"])
        plan = str(prev["plan"])
        recent: list[dict[str, Any]] = list(prev["recent"])
        tokens = int(prev.get("tokens") or 0)
        last: dict[str, Any] = dict(prev["last"])
    else:
        offset, model, steps, plan, recent, last = 0, "", 0, "", [], {}
        tokens = 0

    if st.st_size > offset:
        with log.open("rb") as f:
            f.seek(offset)
            chunk = f.read()
        pos = 0
        for raw_line in chunk.splitlines(keepends=True):
            has_nl = raw_line.endswith(b"\n")
            try:
                row = json.loads(raw_line)
            except ValueError:  # den sidste linje kan være halvt skrevet
                if has_nl:
                    pos += len(raw_line)
                    continue
                break
            pos += len(raw_line)
            if not isinstance(row, dict):
                continue
            last = {"type": row.get("type"), "status": row.get("status"), "has_calls": bool(row.get("tool_calls"))}
            model = str(row.get("model") or model)
            # Det, den selv har læst og skrevet. Genlæst fra cache tælles ikke, for det ville tælle det samme mange gange
            tokens += sum(v for k in ("input_tokens", "output_tokens") if isinstance(v := row.get(k), int))
            for call in row.get("tool_calls") or ():
                if not isinstance(call, dict):
                    continue
                steps += 1
                if call.get("name") == "update_steps":
                    updated = _plan([call])
                    if updated:
                        plan = updated
                recent.append(_step(call))
                if len(recent) > RECENT_STEPS:
                    del recent[:-RECENT_STEPS]
        offset += pos

    # Et svar uden flere værktøjer er dens sidste ord
    done = last.get("type") == "PLANNER_RESPONSE" and last.get("status") == "DONE" and not last.get("has_calls")
    out = {
        "model": str(model),
        "count": steps,
        "tokens": tokens,
        "done": done,
        "at": st.st_mtime,
        "plan": plan,
        "step": None if done or not recent else recent[-1],
        "recent_steps": list(recent),
    }
    state = {"ino": st.st_ino, "offset": offset, "model": model, "count": steps, "tokens": tokens, "plan": plan, "recent": recent, "last": last, "out": out}
    with _lock:
        _read[log] = (mark, state)
        _read.move_to_end(log)
        while len(_read) > CACHE_MAX:
            _read.popitem(last=False)
    return out


def _own_programs(cids: set[str], session: str) -> dict[str, list[int]]:
    """De hjælpere, der kører som deres egen agy. Kun dem kan stoppes for sig. Et program, der bare nævner nummeret, er det ikke."""
    found: dict[str, list[int]] = {}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            words = (d / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")[:-1]
        except OSError:
            continue
        if "agy" not in (Path(w).name for w in words[:2]) or session in words:
            continue
        said = {w.split("=", 1)[-1] for w in words if re.fullmatch(r"(?:--?[\w-]+=)?[\w-]{6,64}", w)}
        for cid in cids & said:
            found.setdefault(cid, []).append(int(d.name))
    return found


def stop_helper(provider: str, session: str, helper_id: str) -> dict[str, Any]:
    """Stopper én af Geminis hjælpere, når den har sit eget program."""
    cid = helper_id.removeprefix(f"g:{provider}:")
    h = next((h for h in rows(provider, session, 0) if h["id"] == cid and not h.get("done")), None) if cid != session else None
    if not h:
        return {"ok": False, "reason": "Den er allerede færdig"}
    pids = _own_programs({cid}, session).get(cid) or []
    if not pids:
        return {"ok": False, "reason": "Den kan ikke stoppes for sig selv. Stop hele svaret i stedet"}
    for pid in pids:
        programs.send(programs.family(pid), signal.SIGTERM)
    return {"ok": True, "reason": ""}


def rows(provider: str, session: str, since: float) -> list[dict[str, Any]]:
    """Dem, samtalen har haft i gang siden `since`. De færdige bliver stående, til svaret er slut."""
    if not session or not re.fullmatch(r"[\w-]{6,64}", session):
        return []
    brain, out, seen = _brain(provider), [], {session}

    def look(parent: str, deep: int) -> None:
        folder = brain / parent / ".system_generated" / "subagents"
        try:
            files = list(folder.glob("*.json"))
        except OSError:
            return
        for path in files:
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                cid, born = str(d["conversationId"]), path.stat().st_mtime
                if cid in seen or not re.fullmatch(r"[\w-]{6,64}", cid) or str(d.get("state", "")).endswith("KILLED"):
                    continue
                seen.add(cid)
                log = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
                try:
                    p = _progress(log)
                except OSError:  # lige sat i gang og har ikke skrevet endnu
                    p = {"model": "", "count": 0, "done": False, "at": born, "plan": "", "step": None, "recent_steps": []}
                if max(born, p["at"]) < since - SLACK_S:
                    continue
                role = str((d.get("subagentDescriptor") or {}).get("role") or "")[:flow.LABEL]
                out.append({
                    "kind": "helper",
                    "id": cid,
                    "helper_id": f"g:{provider}:{cid}",
                    "name": role,
                    "model": re.sub(r"-(low|medium|high|xhigh|max)$", "", p["model"]),
                    "since": born,
                    "at": p["at"],
                    "step": p["step"],
                    "recent_steps": p["recent_steps"],
                    "steps": p["count"],
                    **({"tokens": p["tokens"]} if p.get("tokens") else {}),
                    "plan": p["plan"],
                    "can_stop": False,
                    **({"done": True} if p["done"] else {"say": "Tænker" if p["count"] else "Går i gang"}),
                })
                if deep > 1:
                    look(cid, deep - 1)
            except (OSError, ValueError, KeyError, TypeError):
                continue

    look(session, MAX_DEPTH)
    if active := {h["id"] for h in out if not h.get("done")}:
        own = _own_programs(active, session)
        for h in out:
            if h["id"] in own:
                h.update(can_stop=True, task=h["helper_id"])  # task er det, siden viser en stopknap for
    out.sort(key=lambda h: (bool(h.get("done")), h["since"]))
    return out[:MOST]
