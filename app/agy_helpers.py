"""Geminis egne hjælpere. agy melder dem ikke i sit svar, men skriver dem ned i samtalens mappe: hvem de er, og hvert trin, de tager.

Der læses kun i filerne, så listen også virker for et svar, en ældre udgave af hubben stadig har i gang.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app import accounts, flow

MOST = 24
SLACK_S = 5  # filen kan være skrevet lige inden, hubben noterede, at svaret var begyndt

_read: dict[Path, tuple[tuple[int, int], dict[str, Any]]] = {}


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
    name = str(call.get("name") or "")
    if name == "call_mcp_tool":
        name, args = f"mcp__{args.get('ServerName') or ''}__{args.get('ToolName') or ''}", args.get("Arguments")
    step = flow.step(name, args)
    said = str(args.get("toolSummary") or "") if isinstance(args, dict) else ""
    return {"kind": step["kind"], "label": said[:flow.LABEL] or step["label"]}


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
    mark = (st.st_mtime_ns, st.st_size)
    if (kept := _read.get(log)) and kept[0] == mark:
        return kept[1]
    calls: list[dict[str, Any]] = []
    last: dict[str, Any] = {}
    model, steps = "", 0
    with log.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:  # den sidste linje kan være halvt skrevet
                continue
            last = row
            model = row.get("model") or model
            for call in row.get("tool_calls") or ():
                steps += 1
                calls.append(call)
    # Et svar uden flere værktøjer er dens sidste ord
    done = last.get("type") == "PLANNER_RESPONSE" and last.get("status") == "DONE" and not last.get("tool_calls")
    out = {"model": str(model), "count": steps, "done": done, "at": st.st_mtime, "plan": _plan(calls), "step": None if done or not calls else _step(calls[-1])}
    if len(_read) > 200:
        _read.clear()
    _read[log] = (mark, out)
    return out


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
                    p = {"model": "", "count": 0, "done": False, "at": born, "plan": "", "step": None}
                if max(born, p["at"]) < since - SLACK_S:
                    continue
                role = str((d.get("subagentDescriptor") or {}).get("role") or "")[:flow.LABEL]
                out.append({"kind": "helper", "name": role, "model": re.sub(r"-(low|medium|high|xhigh|max)$", "", p["model"]), "since": born, "at": p["at"], "step": p["step"], "steps": p["count"], "plan": p["plan"],
                            **({"done": True} if p["done"] else {"say": "Tænker" if p["count"] else "Går i gang"})})
                if deep:
                    look(cid, deep - 1)
            except (OSError, ValueError, KeyError, TypeError):
                continue

    look(session, 1)
    out.sort(key=lambda h: (bool(h.get("done")), h["since"]))
    return out[:MOST]
