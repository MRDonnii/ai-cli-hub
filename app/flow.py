"""Et svar, som det faktisk forløb: tekst og arbejdstrin i den rækkefølge, de kom."""
from __future__ import annotations

import json
import re
import time
from typing import Any

from app import explain

LABEL = 140
DETAIL = 400
OUT = 1500
MAX_PARTS = 300
MAX_STEPS = 80  # pr. gruppe
KEEP_OUT = 60_000  # så meget af svarene fra værktøjer gemmes i alt

_KINDS = {
    "bash": "command", "run_command": "command", "command_execution": "command", "shell": "command", "terminal": "command", "powershell": "command",
    "read": "read", "read_file": "read", "view_file": "read", "file_read": "read", "notebookread": "read",
    "edit": "edit", "write": "edit", "multiedit": "edit", "notebookedit": "edit", "file_change": "edit", "edit_file": "edit", "write_file": "edit",
    "write_to_file": "edit", "replace_file_content": "edit", "multi_replace_file_content": "edit", "sed_file": "edit", "notebook_edit": "edit", "apply_patch": "edit",
    "grep": "search", "glob": "search", "find": "search", "grep_search": "search", "toolsearch": "search", "codebase_search": "search", "list_dir": "search",
    "websearch": "web", "webfetch": "web", "web_search": "web", "search_web": "web", "read_url_content": "web",
    "agent": "agent", "task": "agent", "workflow": "agent", "invoke_subagent": "agent",
    "todowrite": "plan", "update_plan": "plan", "update_steps": "plan", "todo_list": "plan",
    "askuserquestion": "ask", "exitplanmode": "ask",
}
_GENERIC = {
    "command": "Kører en kommando", "read": "Læser en fil", "edit": "Retter en fil", "search": "Søger", "web": "Søger på nettet",
    "agent": "Sætter en hjælper i gang", "plan": "Opdaterer planen", "ask": "Har et spørgsmål", "tool": "Bruger et værktøj",
}


def _one_line(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _base(path: Any) -> str:
    return str(path or "").rstrip("/").rsplit("/", 1)[-1]


def tool_name(name: str) -> str:
    """mcp__home-assistant__ha_get_state -> home assistant: get state"""
    parts = [p for p in name.split("__") if p and p != "mcp"]
    words = [re.sub(r"[_-]+", " ", p).strip() for p in parts]
    return ": ".join(words[-2:]) if words else name


def kind_of(name: str) -> str:
    return _KINDS.get(name.lower()) or "tool"


def step(name: str, given: Any = None) -> dict[str, Any]:
    """Ét arbejdstrin med en tekst, man kan læse."""
    if name == "call_mcp_tool" and isinstance(given, dict) and given.get("ToolName"):  # Geminis måde at bruge et andet programs værktøj på
        name, given = f"mcp__{given.get('ServerName') or ''}__{given['ToolName']}", given.get("Arguments") or {}
    name = name.removeprefix("mcp__rum__")  # værktøjerne i en gæsts lukkede rum er de samme som de almindelige
    d = dict(given) if isinstance(given, dict) else {}
    for key in list(d):  # Gemini skriver navnene med stort
        d.setdefault({"Path": "path", "Pattern": "pattern", "Description": "description", "SearchPath": "path"}.get(key, key), d[key])
    kind = kind_of(name)
    label, detail = "", ""
    own: dict[str, Any] = {}  # hubbens egen sætning, når AI'en ikke selv har beskrevet trinnet
    path = d.get("file_path") or d.get("path") or d.get("notebook_path") or d.get("AbsolutePath") or d.get("TargetFile")
    if kind == "command":
        detail = d.get("command") or d.get("CommandLine") or ""
        label = d.get("description") or d.get("toolSummary") or ""
        if not label:
            own = explain.command(detail or (given if isinstance(given, str) else ""))
            label = own.get("label") or detail
    elif kind in ("read", "edit"):
        label, detail = _base(path), str(path or "")
    elif name.lower() == "toolsearch":
        own = {**explain.tool(name, {}), "about": ""}
        label, detail = own["label"], str(d.get("query") or "")
    elif kind == "search":
        label = d.get("pattern") or d.get("query") or d.get("Query") or _base(path)
        detail = " i ".join(str(x) for x in (label, path) if x)
    elif kind == "web":
        label = detail = d.get("query") or d.get("url") or d.get("Url") or ""
    elif kind == "agent":
        label, detail = d.get("description") or d.get("name") or "", _one_line(d.get("prompt"), DETAIL)
    elif kind == "plan":
        todos = d.get("todos") or d.get("plan") or []
        marks = {"completed": "✓", "in_progress": "●"}
        detail = "\n".join(f"{marks.get(t.get('status'), '○')} {t.get('content') or t.get('step') or ''}" for t in todos if isinstance(t, dict))
        now = next((t for t in todos if isinstance(t, dict) and t.get("status") == "in_progress"), None)
        label = (now or {}).get("activeForm") or (now or {}).get("content") or (now or {}).get("step") or ""
    elif kind == "ask":
        asked = d.get("questions")
        label = "Planen er klar" if "plan" in d else asked[0].get("question") if isinstance(asked, list) and asked and isinstance(asked[0], dict) else ""
        d = {}
        given = None
    elif kind == "tool":
        own = explain.tool(name, d)
        label = own.get("label") or tool_name(name)
        detail = json.dumps(d, ensure_ascii=False) if d else ""
    if not d and given and not isinstance(given, dict) and str(given) != name and kind != "tool":
        detail = str(given)
        label = own.get("label") or detail
    elif not d and given and str(given) != name:
        detail = str(given)
    return {
        "kind": kind,
        "label": _one_line(label, LABEL) or _GENERIC[kind],
        "detail": str(detail)[:DETAIL] if kind == "plan" else _one_line(detail, DETAIL),
        **({"plain": True} if own.get("plain") else {}),
        **({"about": own["about"]} if own.get("about") else {}),
    }


def words(item: dict[str, Any]) -> str:
    """Trinnet som én linje, til lister og beskeder."""
    return f"{item['label']}: {item['about']}" if item.get("about") else item["label"]


def result_text(content: Any) -> str:
    if isinstance(content, list):
        content = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    text = str(content or "").strip()
    return text if len(text) <= OUT else f"{text[:OUT]}\n…"


def said(block: dict[str, Any]) -> str:
    """Claude skriver korte linjer om, hvad den er i gang med, som "tanker". Claude-appen viser dem i samtalen, så det
    gør hubben også. Lange tanker er overvejelser og bliver, hvor de var."""
    text = str(block.get("thinking") or "").strip() if block.get("type") == "thinking" else ""
    return text if 0 < len(text) <= 600 else ""


class Flow:
    """Samler svaret, mens det bliver til, og siger, hvilken del der er ny eller ændret."""

    def __init__(self) -> None:
        self.parts: list[dict[str, Any]] = []
        self._where: dict[str, tuple[int, dict[str, Any]]] = {}
        self._newest: dict[str, Any] = {}

    def text(self, chunk: str) -> None:
        if self.parts and self.parts[-1]["t"] == "text" and not self.parts[-1].get("raw"):
            self.parts[-1]["text"] += chunk
        elif chunk.strip():
            self._close_open()
            self.parts.append({"t": "text", "text": chunk.lstrip("\n")})

    def fault(self, note: str, raw: str) -> None:
        """Hvorfor svaret ikke blev færdigt. raw er udbyderens egne ord, som kan foldes ud."""
        self._close_open()
        self.parts.append({"t": "text", "text": note, "raw": raw[-1500:]})

    def unread(self, ids: Any) -> list[str]:
        """Tager de sidste beskeder ud igen, når agenten ikke nåede at gøre noget ved dem."""
        gone = []
        while self.parts and self.parts[-1]["t"] == "said" and self.parts[-1].get("id") in ids:
            gone.append(self.parts.pop()["id"])
        return gone

    def said(self, item: dict[str, Any]) -> int:
        """Brugeren skrev noget, mens der blev arbejdet, og agenten har læst det her."""
        self.parts.append({"t": "said", "text": item.get("content", ""), "steps": [], **item})  # text og steps: en side fra før 4.23 skal kunne vise den
        return len(self.parts) - 1

    def begin(self, key: str, name: str, given: Any = None) -> int:
        """Et nyt trin, eller flere oplysninger om et, der allerede er vist. Giver nummeret på den del, der er ændret."""
        now = time.time()
        if key and key in self._where:
            at, item = self._where[key]
            item.pop("plain", None)
            item.pop("about", None)
            item.update(step(name, given))
            self._newest = item
            return at
        if not self.parts or self.parts[-1]["t"] != "work":
            self.parts.append({"t": "work", "steps": []})
        at = len(self.parts) - 1
        item = {**step(name, given), "done": False, "at": now}
        steps = self.parts[at]["steps"]
        steps.append(item)
        self._newest = item
        if len(steps) > MAX_STEPS:
            cut = len(steps) - MAX_STEPS
            self.parts[at]["cut"] = self.parts[at].get("cut", 0) + cut
            gone = {id(s) for s in steps[:cut]}
            del steps[:-MAX_STEPS]
            self._where = {k: v for k, v in self._where.items() if id(v[1]) not in gone}
        if key:
            self._where[key] = (at, item)
        return at

    def describe(self, key: str, said: str) -> None:
        """AI'ens egen forklaring på et trin, når den kommer et andet sted fra end selve trinnet."""
        if said and key in self._where:
            item = self._where[key][1]
            item["label"] = _one_line(said, LABEL)
            item.pop("plain", None)
            item.pop("about", None)

    def end(self, key: str, out: Any = None, bad: bool = False, told: dict[str, Any] | None = None) -> int | None:
        """told er spørgsmål og svar. Så siger de det hele, og værktøjets egen tekst er kun til Claude."""
        if key not in self._where:
            return None
        at, item = self._where[key]
        self._newest = item
        self._finish(item)
        if told:
            item.update(told)
            return at
        if text := result_text(out):
            item["out"] = text
        if bad:
            item["bad"] = True
        return at

    def helper(self, key: str, name: str, given: Any = None) -> int | None:
        """En hjælpeagent er i gang med noget. Det vises på dens eget trin og ikke som et nyt."""
        if key not in self._where:
            return None
        at, item = self._where[key]
        self._newest = item
        item["sub"] = item.get("sub", 0) + 1
        item["now"] = words(step(name, given))
        return at

    def news(self, at: int) -> dict[str, Any] | None:
        """Kun det trin, der lige er ændret. Hele gruppen sendes, når den er ny. Den kan fylde over 100 KB.
        Ingenting, når trinnet er så gammelt, at det ikke længere vises."""
        part = self.parts[at]
        nr = next((i for i, s in enumerate(part["steps"]) if s is self._newest), None)
        if nr is None:
            return None
        if len(part["steps"]) == 1:
            return {"type": "part", "at": at, "part": part}
        return {"type": "step", "at": at, "nr": nr, "step": self._newest, "cut": part.get("cut", 0)}

    @staticmethod
    def _finish(item: dict[str, Any]) -> None:
        if not item.get("done"):
            item["done"] = True
            item["ms"] = max(0, int((time.time() - item.get("at", time.time())) * 1000))
            item.pop("now", None)

    def _close_open(self) -> None:
        for part in self.parts:
            for item in part.get("steps", ()):
                self._finish(item)

    def doing(self) -> str:
        """Det, der sker lige nu, med få ord."""
        for part in reversed(self.parts):
            for item in reversed(part.get("steps", ())):
                if not item.get("done"):
                    return item.get("now") or words(item)
        return ""

    def saved(self) -> list[dict[str, Any]]:
        self._close_open()
        left, out = KEEP_OUT, []
        old = len(self.parts) - MAX_PARTS
        for part in reversed([p for i, p in enumerate(self.parts) if i >= old or p["t"] == "said"]):  # brugerens egne ord findes kun her
            if part["t"] == "text":
                if part["text"].strip():
                    out.append({"t": "text", "text": part["text"].strip(), **({"raw": part["raw"]} if part.get("raw") else {}), **({"summary": part["summary"]} if part.get("summary") else {})})
                continue
            if part["t"] == "said":
                out.append(part)
                continue
            steps = []
            for item in reversed(part["steps"]):
                item = {k: v for k, v in item.items() if k != "at"}
                left -= len(item.get("out", ""))
                if left < 0:
                    item.pop("out", None)
                steps.append(item)
            out.append({**part, "steps": steps[::-1]})
        return out[::-1]


def stopped(parts: list[dict[str, Any]], note: str) -> list[dict[str, Any]]:
    """Et svar fra en kladde. Hvor længe det sidste trin nåede at vare, ved ingen."""
    for part in parts:
        for item in part.get("steps", ()):
            item["done"] = True
            item.pop("now", None)
    flow = Flow()
    flow.parts = parts
    flow.text(f"\n\n{note}")
    return flow.saved()


def _more_changed(have: dict[str, Any] | None, step_id: str, new: list[dict[str, Any]]) -> dict[str, Any]:
    """Lægger filer til dem, svaret i forvejen har ændret. src er de trin, ændringerne kan hentes fra igen."""
    files = {f["p"]: f for f in (have or {}).get("files") or ()}
    for f in new:
        old = files.get(f["p"])
        both = {n: None if old[n] is None or f[n] is None else old[n] + f[n] for n in ("a", "d")} if old else {}
        files[f["p"]] = {**f, "k": old["k"] if old else f["k"], **both}
    return {"src": [*((have or {}).get("src") or ()), step_id], "files": list(files.values())}


def join_changed(*many: dict[str, Any]) -> dict[str, Any]:
    """Ændringerne fra flere afsnit af det samme svar."""
    out: dict[str, Any] = {}
    for one in many:
        out = {"files": _more_changed(out, "", one.get("files") or [])["files"], "src": [*(out.get("src") or ()), *(one.get("src") or ())]}
    return out


def fold(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lægger arbejdstrin fra en samtalefil ind i svaret, de hører til. Resultaterne finder deres trin igen."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "result":
            left = dict(m["ids"])  # én besked kan have svar på flere trin
            for prev in reversed(out[-40:]):
                for hit in prev.get("work") or ():
                    if hit.get("id") not in left:
                        continue
                    hit["done"] = True
                    hit.update((m.get("told") or {}).get(hit["id"]) or {})
                    if left.pop(hit["id"]):
                        hit["bad"] = True
                    elif file := (m.get("files") or {}).get(hit["id"]):
                        prev["changed"] = _more_changed(prev.get("changed"), hit["id"], file)
                if not left:
                    break
            continue
        if m["role"] in ("shortened", "usage"):
            if out and (m["role"] == "shortened" or out[-1]["role"] == "assistant"):
                out[-1] = {**out[-1], **({"usage": m["usage"]} if m["role"] == "usage" else {"compact_boundary": True})}
            continue
        if m["role"] != "work":
            out.append(m)
            continue
        if not out or out[-1]["role"] != "assistant":
            out.append({**m, "role": "assistant", "content": "", "work": []})
        last = out[-1]
        # En kopi, for den gamle besked kan allerede være givet videre til en, der er ved at gemme den.
        last = out[-1] = {**last, "work": [*(last.get("work") or []), *m["work"]][-MAX_STEPS:]}
    return out


def codex_call(p: dict[str, Any]) -> dict[str, Any] | None:
    """Et arbejdstrin fra en af Codex' egne samtalefiler."""
    kind = p.get("type")
    if kind not in ("function_call", "custom_tool_call", "local_shell_call", "web_search_call"):
        return None
    given: Any = p.get("arguments") or p.get("input") or p.get("action") or ""
    if isinstance(given, str) and given.startswith("{"):
        try:
            given = json.loads(given)
        except ValueError:
            pass
    name = str(p.get("name") or ("web_search" if kind == "web_search_call" else "shell"))
    if isinstance(given, dict) and (cmd := given.get("command") or given.get("cmd")):
        name, given = "shell", {"command": cmd[-1] if isinstance(cmd, list) and cmd else cmd}
    elif name == "exec" and isinstance(given, str):
        if "tools.apply_patch(" in given and "exec_command(" not in given:
            return None  # filerne kommer for sig med det, der blev ændret
        # Nogle udgaver skriver et lille program, der kører kommandoen: exec_command({cmd:"ls"})
        inner = re.search(r'cmd:\s*("(?:[^"\\]|\\.)*")', given)
        try:
            given = json.loads(inner.group(1)) if inner else given
        except ValueError:
            pass
        name, given = "shell", {"command": given}
    done = kind == "web_search_call"
    return {"id": str(p.get("call_id") or p.get("id") or ""), **step(name, given), **({"done": True} if done else {})}
