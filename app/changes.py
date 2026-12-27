"""Hvilke filer et svar har ændret, og hvad der er ændret.

Agenterne fortæller hver sin del: Claude sender ændringen med linjenumre, Codex skriver den i sin samtalefil, og Gemini
skriver, hvad der blev byttet ud. Sammen med filen, som den så ud lige efter, giver det teksten før og efter."""
from __future__ import annotations

import asyncio
import errno
import gzip
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import accounts, flow, media
from app.auth import get_current_user

HOME = media.HOME
STORE = media.DATA_DIR / "changes"
MAX_FILE = 2_000_000  # større filer gemmes og sammenlignes ikke
MAX_ANSWER = 40_000_000
MAX_STORE = 500_000_000
MAX_AGE = 180 * 86400
MAX_ROWS = 12_000
MAX_LINE = 500
MAX_FILES = 300

OUTSIDE = "Filen ligger uden for de mapper, hubben må vise."
HIDDEN = "Skjulte filer kan indeholde adgangskoder, så indholdet vises ikke."
UNSEEN = "Ændringen kan ikke vises. Agenten fortalte kun, at filen blev ændret, ikke hvad der blev ændret."
OLD = "Ændringen kan ikke vises. Svaret er fra før, hubben begyndte at gemme ændringer."
GONE = "Ændringen kan ikke vises. Den er ikke gemt længere."
BRIEF = "Filen blev lavet og slettet igen i det samme svar."
BINARY = "Filen er ikke tekst, så ændringen kan ikke vises."
BIG = "Filen er for stor til at vise ændringen."

# En ændring af én fil: p (sti), k (add, update, delete, write = skrevet forfra), og det, man ved om den: before og after (None = filen fandtes
# ikke), h (stykker med linjenumre), swap (tekst byttet ud, [før, efter]), snap (filen, da agenten gik i gang), from (gammelt navn), mode (den
# slettede fils rettigheder).
Edit = dict[str, Any]
Hunk = dict[str, Any]  # o og n = første linje før og efter, r = linjer med " ", "+" eller "-" foran

router = APIRouter()


# --- Hvilke filer må vises og røres ---

# Skjulte filer kan gemme logins og nøgler. Disse er almindelige projektfiler.
_PLAIN_HIDDEN = re.compile(r"\.(github|gitlab|vscode|gitignore|gitattributes|gitlab-ci\.yml|editorconfig|dockerignore|nvmrc|python-version|(eslint|prettier|babel|stylelint)(rc|ignore)[\w.]*)")


def allowed(path: str, cwd: str = "") -> Path | None:
    """Den rigtige fil, hvis den ligger i en af de mapper, hubben viser filer fra, eller i samtalens egen mappe."""
    if not path.startswith("/") or "\x00" in path or len(path) > 1000:
        return None
    try:
        real = Path(path).resolve()
        if real.is_relative_to(media.ROOMS.resolve()):
            return None
        data = media.DATA_DIR.resolve()
        if real.is_relative_to(data) and not real.is_relative_to(data / "uploads"):  # hubbens egne filer, også når samtalens mappe er en, der ligger udenom
            return None
        if real.is_relative_to(media.TMP.resolve()) and real.exists() and real.stat().st_uid != os.getuid():
            return None
        if media.loose(real):
            return real
        for root in (*media._roots(), *([Path(cwd)] if cwd.startswith("/") else ())):
            root = root.resolve()
            if real != root and real.is_relative_to(root) and all(not p.startswith(".") or _PLAIN_HIDDEN.fullmatch(p) for p in real.relative_to(root).parts):
                return real
    except (OSError, RuntimeError):
        pass
    return None


def refusal(path: str) -> str:
    return HIDDEN if any(p.startswith(".") and not _PLAIN_HIDDEN.fullmatch(p) for p in Path(os.path.normpath(path)).parts) else OUTSIDE


class Unreadable(Exception):
    """Filen kan ikke vises som tekst. Beskeden siger hvorfor."""


def text_of(data: bytes) -> str:
    if len(data) > MAX_FILE:
        raise Unreadable(BIG)
    if b"\x00" in data:
        raise Unreadable(BINARY)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unreadable(BINARY) from None


def read(file: Path) -> str | None:
    """Teksten i en fil, eller None hvis den ikke findes."""
    try:
        if not file.exists():
            return None
        if not file.is_file():
            raise Unreadable(UNSEEN)
        if file.stat().st_size > MAX_FILE:
            raise Unreadable(BIG)
        return text_of(file.read_bytes())
    except OSError:
        raise Unreadable("Filen kan ikke læses.") from None


# --- Forskellen mellem to tekster ---

_HEAD = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def hunks_of(diff: str) -> list[Hunk]:
    out: list[Hunk] = []
    left = [0, 0]  # linjer, stykket mangler. En slettet linje kan selv begynde med "--", så hovedet afgør, hvor det slutter.
    for line in diff.split("\n"):
        if not any(left) and (m := _HEAD.match(line)):
            left = [int(m[2] or 1), int(m[4] or 1)]
            out.append({"o": int(m[1]) + (not left[0]), "n": int(m[3]) + (not left[1]), "r": []})
        elif out and line[:1] == "\\":
            out[-1]["r"].append(line)
        elif any(left):
            sign = line[:1] if line[:1] in ("+", "-") else " "
            left = [left[0] - (sign != "+"), left[1] - (sign != "-")]
            out[-1]["r"].append(line or " ")
    return out


def compare(before: str | None, after: str | None) -> list[Hunk]:
    if (before or "") == (after or ""):
        return []
    if not before or not after:  # en ny eller slettet fil
        text, sign = after or before or "", "+" if after else "-"
        return [{"o": 1, "n": 1, "r": [sign + line for line in text.removesuffix("\n").split("\n")]}]
    with tempfile.TemporaryDirectory(prefix="aendring-") as d:
        for name, text in (("a", before), ("b", after)):
            Path(d, name).write_bytes((text or "").encode("utf-8"))
        proc = subprocess.run(
            ["git", "diff", "--no-index", "--no-color", "--no-ext-diff", "--no-textconv", "--text", "--histogram", "-U3", "--", "a", "b"],
            cwd=d, capture_output=True, timeout=30, env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_DIR": d},
        )
    return hunks_of(proc.stdout.decode("utf-8", errors="replace"))


def count(hunks: Iterable[Hunk]) -> tuple[int, int]:
    rows = [r[:1] for h in hunks for r in h["r"]]
    return rows.count("+"), rows.count("-")


def patch(text: str, hunks: list[Hunk], back: bool = False) -> str | None:
    """Lægger ændringen ind i teksten eller tager den ud igen. None, hvis teksten ikke passer helt til den."""
    take, give, at = ("+", "-", "n") if back else ("-", "+", "o")
    lines = text.split("\n")
    for h in reversed(hunks):
        rows = h["r"]
        ends = {rows[i - 1][:1] for i, r in enumerate(rows) if i and r[:1] == "\\"}
        if len(ends - {" "}) == 1:
            return None  # kun den ene udgave slutter uden linjeskift
        have = [r[1:] for r in rows if r[:1] in (" ", take)]
        want = [r[1:] for r in rows if r[:1] in (" ", give)]
        start = h[at] - 1
        if start < 0 or lines[start:start + len(have)] != have:
            return None
        lines[start:start + len(have)] = want
        if not "".join(lines) and len(lines) == 1:
            lines = [""]
    return "\n".join(lines)


# --- Det, hver agent fortæller ---

def claude_edit(result: Any) -> Edit | None:
    """Svaret på et af Claudes redigeringsværktøjer."""
    if not isinstance(result, dict):
        return None
    path = result.get("filePath") or result.get("notebook_path")
    if not isinstance(path, str) or not ("structuredPatch" in result or "updated_file" in result):
        return None
    if "updated_file" in result:
        return {"p": path, "k": "update", **{k: result[n] for k, n in (("before", "original_file"), ("after", "updated_file")) if isinstance(result.get(n), str)}}
    if result.get("type") == "create":
        return {"p": path, "k": "add", "before": None, "after": str(result.get("content") or "")}
    hunks = [{"o": int(h.get("oldStart") or 1), "n": int(h.get("newStart") or 1), "r": [str(x) for x in h.get("lines") or ()]} for h in result.get("structuredPatch") or () if isinstance(h, dict)]
    edit: Edit = {"p": path, "k": "update", "h": hunks}
    if isinstance(result.get("originalFile"), str):
        edit["before"] = result["originalFile"]
        after = result.get("content") if result.get("type") == "update" else patch(edit["before"], hunks)
        if isinstance(after, str):
            edit["after"] = after
    return edit


def codex_edits(changes: Any) -> list[Edit]:
    """En ændring fra Codex' samtalefil: {sti: {type, content | unified_diff}}."""
    out: list[Edit] = []
    for path, c in changes.items() if isinstance(changes, dict) else ():
        kind = c.get("type") if isinstance(c, dict) else ""
        if kind == "add":
            out.append({"p": path, "k": "add", "before": None, "after": str(c.get("content") or "")})
        elif kind == "delete":
            out.append({"p": path, "k": "delete", "after": None, **({"before": c["content"]} if isinstance(c.get("content"), str) else {})})
        elif kind == "update":
            edit: Edit = {"p": c.get("move_path") or path, "k": "update", "h": hunks_of(str(c.get("unified_diff") or ""))}
            if c.get("move_path"):
                edit["from"] = path
            out.append(edit)
    return out


def unwrap(args: Any) -> dict[str, Any]:
    """Gemini skriver nogle gange hver værdi som JSON inde i JSON. Er teksten skåret over, er værdien None."""
    given = dict(args) if isinstance(args, dict) else {}
    texts = {k: v for k, v in given.items() if isinstance(v, str)}
    if not all(re.match(r'["\[{\d-]|(true|false|null)$', v) for v in texts.values()):
        return given
    for key, value in texts.items():
        try:
            given[key] = json.loads(value, strict=False)
        except ValueError:
            given[key] = None
    return given


def gemini_edit(name: str, args: Any, said: str = "") -> Edit | None:
    """said er det, værktøjet svarede."""
    given = unwrap(args)
    path = given.get("Path") or given.get("TargetFile") or given.get("AbsolutePath")
    if not isinstance(path, str) or flow.kind_of(name) != "edit":
        return None
    on = lambda key: str(given.get(key)).lower() == "true"
    content = given.get("Content", given.get("CodeContent"))
    if isinstance(content, str) and not on("Append"):
        # Stod der noget i filen i forvejen, siger Gemini det ikke.
        return {"p": path, "after": content, **({"k": "write"} if on("Overwrite") else {"k": "add", "before": None})}
    chunks = next((given[k] for k in ("Edits", "ReplacementChunks") if isinstance(given.get(k), list)), [given])
    swaps = [["", content]] if isinstance(content, str) else [
        [c.get("Target", c.get("TargetContent")), c.get("Replacement", c.get("ReplacementContent"))] for c in chunks if isinstance(c, dict)
    ]
    known = swaps and all(isinstance(x, str) for pair in swaps for x in pair)
    line = re.search(r"starting at line (\d+)", said)
    return {"p": path, "k": "update", **({"swap": swaps} if known else {}), **({"line": int(line[1])} if line else {})}


# --- Fra det, man ved, til før og efter ---

def _back(edit: Edit) -> str | None:
    """Teksten før ændringen, regnet baglæns fra teksten efter."""
    text = edit["after"]
    if edit.get("h"):
        return patch(text, edit["h"], back=True)
    for old, new in reversed(edit.get("swap") or ()):
        if not old and new and text.endswith(new):  # skrevet til sidst i filen
            text = text.removesuffix(new)
        elif new and text.count(new) == 1:
            text = text.replace(new, old, 1)
        else:
            return None
    return text if edit.get("swap") else None


def resolve(edits: list[Edit], now: Edit) -> list[Edit]:
    """Fylder hullerne bagfra: det, filen er nu (now = {"after": …}, tom når det ikke vides), var teksten efter den sidste ændring."""
    out = []
    for e in reversed(edits):
        e = dict(e)
        if "after" not in e and "after" in now:
            e["after"] = now["after"]
        if "before" not in e and isinstance(e.get("after"), str) and (before := _back(e)) is not None:
            e["before"] = before
        # Filen fra lige før er kun til at stole på, når den er anderledes end bagefter.
        if "before" not in e and "snap" in e and "after" in e and e["snap"] != e["after"]:
            e["before"] = e["snap"]
        now = {"after": e["before"]} if "before" in e else {}
        out.append(e)
    return out[::-1]


def whole(edits: list[Edit]) -> bool:
    """Alle ændringerne passer sammen, så de kan vises og fortrydes som én."""
    return all("before" in e and "after" in e for e in edits) and all(a["after"] == b["before"] for a, b in zip(edits, edits[1:]))


def brief(edits: list[Edit]) -> bool:
    """Filen fandtes hverken før eller efter."""
    return len(edits) == 1 and edits[0].get("before", "") is None and edits[0].get("after", "") is None


def merge(edits: list[Edit]) -> list[Edit]:
    first, last = edits[0], edits[-1]
    if not whole(edits):
        return edits[-40:]
    one = {"p": last["p"], "k": "update", "before": first["before"], "after": last["after"]}
    if moved := next((e["from"] for e in edits if e.get("from")), ""):
        one["from"] = moved
    if one["after"] is None and "mode" in last:
        one["mode"] = last["mode"]
    one["k"] = "add" if one["before"] is None else "delete" if one["after"] is None else "update"
    return [one]


def shown(edit: Edit) -> list[Hunk] | None:
    if edit.get("h"):
        return edit["h"]
    if "before" in edit and "after" in edit:
        return compare(edit["before"], edit["after"])
    if edit.get("swap"):  # hvor i filen, det er, vides ikke altid
        line = edit.get("line")
        return [{**h, "o": line and line + h["o"] - 1 or 0, "n": line and line + h["n"] - 1 or 0} for pair in edit["swap"] for h in compare(*pair)]
    if edit["k"] == "write" and "after" in edit:
        return compare(None, edit["after"])
    return None


def summary(path: str, edits: list[Edit], why: str = "") -> dict[str, Any]:
    """Det, der står på linjen under svaret: sti, slags og antal linjer (None, når de ikke kendes)."""
    parts = [] if why else [shown(e) for e in edits]
    known = bool(parts) and all(p is not None for p in parts)
    plus, minus = count(h for p in parts for h in p or ()) if known else (None, None)
    kind = "add" if edits[0]["k"] == "add" else edits[-1]["k"]
    if kind == "write" and "before" not in edits[-1]:
        minus = None
    return {"p": path, "k": kind, "a": plus, "d": minus}


def gemini_summary(edit: Edit, said: str) -> dict[str, Any]:
    """Gemini fortæller selv antallet af linjer, når den er færdig med en fil."""
    found = re.search(r"\(\+(\d+)/-(\d+) lines\)", said)
    if found:
        return {"p": edit["p"], "k": "update", "a": int(found[1]), "d": int(found[2])}
    return summary(edit["p"], [edit])


def by_path(edits: Iterable[Edit]) -> dict[str, list[Edit]]:
    out: dict[str, list[Edit]] = {}
    for e in edits:
        if e.get("from") and e["from"] in out:
            out[e["p"]] = out.pop(e["from"])
        out.setdefault(e["p"], []).append(e)
    return out


# --- Mens svaret bliver til ---

class Recorder:
    """Følger med i et svar og husker filerne før og efter."""

    def __init__(self, provider: str, cwd: str) -> None:
        self.provider, self.cwd, self.began = provider, cwd, time.time()
        self.id = ""
        self.session = ""
        self.edits: list[Edit] = []
        self.now: dict[str, Edit] = {}  # filen lige efter den seneste ændring
        self.snaps: dict[str, dict[str, Edit]] = {}
        self.waiting: list[tuple[str, list[Edit]]] = []  # endnu ikke fundet i agentens samtalefil
        self.used = 0
        self.dirty: set[str] = set()
        self.files: dict[str, dict[str, Any]] = {}
        self.kept: dict[str, dict[str, Any]] = {}
        self.unsaved = False

    async def see(self, ev: dict[str, Any]) -> None:
        """Kaldes med hver linje fra agenten. Må aldrig vælte et svar."""
        try:
            if ev.get("tool_use_result"):
                if edit := claude_edit(ev["tool_use_result"]):
                    await asyncio.to_thread(self._add, [edit])
            elif ev.get("type") == "thread.started":
                self.session = str(ev.get("thread_id") or "")
            elif (item := ev.get("item")) and isinstance(item, dict) and item.get("type") == "file_change":
                await asyncio.to_thread(self._codex, ev["type"], item)
            elif ev.get("event") == "init":
                self.session = str(ev.get("conversation_id") or "")
            elif ev.get("event") == "step_update":
                await asyncio.to_thread(self._gemini, ev.get("step_update") or {})
        except Exception as exc:
            print(f"[AI-CLI-Hub] En ændring kunne ikke huskes: {exc!r}", flush=True)

    def _full(self, path: Any) -> str:
        path = str(path or "")
        return os.path.normpath(path if path.startswith("/") else os.path.join(self.cwd, path)) if path else ""

    def _snap(self, path: str) -> Edit:
        file = allowed(path, self.cwd)
        if not file:
            return {"why": refusal(path)}
        try:
            return {"after": read(file)}
        except Unreadable as exc:
            return {"why": str(exc)}

    def _start(self, key: str, paths: Iterable[str]) -> None:
        snaps = self.snaps[key] = {p: self._snap(p) for p in paths if p}
        for path, snap in snaps.items():
            if snap.get("after") is None:
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            if snap["after"] == "" and st.st_mtime > self.began - 2:
                del snap["after"]  # agenten kan være ved at skrive den
            snap["mode"] = stat.S_IMODE(st.st_mode)

    def _add(self, edits: list[Edit], key: str = "") -> None:
        for e in edits:
            e["p"] = self._full(e["p"])
            snap = self.snaps.get(key, {}).get(e["p"], {})
            if "after" in snap and "before" not in e:
                e["snap"] = snap["after"]
            if "mode" in snap and e["k"] == "delete":
                e["mode"] = snap["mode"]
            self.now[e["p"]] = self._snap(e["p"])
            self.dirty.add(e["p"])
        self.snaps.pop(key, None)
        self.edits.extend(edits)
        self._settle()

    def _codex(self, kind: str, item: dict[str, Any]) -> None:
        key = str(item.get("id") or "")
        changes = [c for c in item.get("changes") or () if isinstance(c, dict) and c.get("path")]
        if kind == "item.started":
            self._start(key, [self._full(c["path"]) for c in changes])
        elif kind == "item.completed" and item.get("status") != "failed":
            edits: list[Edit] = []
            for c in changes:
                e: Edit = {"p": self._full(c["path"]), "k": c.get("kind") or "update"}
                if e["k"] == "add":
                    e["before"] = None
                elif e["k"] == "delete":
                    e["after"] = None
                edits.append(e)
            self.waiting.append((key, edits))
            self._add(edits, key)

    def _gemini(self, su: dict[str, Any]) -> None:
        info = su.get("tool_info") or {}
        name = str(su.get("tool_name") or info.get("name") or "")
        edit = gemini_edit(name, info.get("parameters"))
        if not edit:
            return
        key, state, path = str(su.get("step_index", "")), str(su.get("state", "")).upper(), self._full(edit["p"])
        if state == "ACTIVE":
            self._start(key, [path])
        elif state in ("DONE", "COMPLETED"):
            edit.pop("after", None)  # filen selv er mere præcis
            if "after" in (was := self.snaps.get(key, {}).get(path, {})) and was["after"] is None:
                edit.update(k="add", before=None)
            self.waiting.append((key, [edit]))
            self._add([edit], key)

    def _find(self) -> None:
        """Finder resten af historien i agentens egen samtalefil. Den bliver tit først skrevet lidt efter."""
        if not self.waiting or not self.session:
            return
        if accounts.is_agy(self.provider):
            calls = gemini_calls(gemini_log(self.session))
            for key, edits in [w for w in self.waiting if w[0] in calls]:
                hit = gemini_edit(*calls[key]) or {}
                edits[0].update({k: hit[k] for k in ("swap", "line") if k in hit})
                self.dirty.add(edits[0]["p"])
            self.waiting = [w for w in self.waiting if w[0] not in calls]
            return
        found = [i for i in codex_changes(codex_log(self.provider, self.session), self.began) if i.get("status") != "failed"][self.used:]
        for (_, edits), item in zip(self.waiting, found):
            told = {self._full(e.get("from") or e["p"]): e for e in codex_edits(item.get("changes"))}
            for e in edits:
                if hit := told.get(e["p"]):
                    if hit.get("from"):
                        e.update(p=self._full(hit["p"]), **{"from": e["p"]})
                        self.now[e["p"]] = self._snap(e["p"])
                    e.update({k: v for k, v in hit.items() if k not in ("p", "from")})
                    self.dirty.add(e["p"])
        done = min(len(self.waiting), len(found))
        self.waiting, self.used = self.waiting[done:], self.used + done

    def _settle(self) -> None:
        """Regner de filer om, der er ændret siden sidst."""
        self._find()
        groups = by_path(self.edits)
        for path in self.files.keys() - groups.keys():  # filen har fået et nyt navn
            del self.files[path], self.kept[path]
        for path in [p for p in groups if p in self.dirty]:
            now = self.now.get(path, {})
            edits = merge(resolve(groups[path], now if "after" in now else {}))
            self.unsaved = True
            if brief(edits):
                self.kept.pop(path, None)
                self.files.pop(path, None)
                continue
            used = sum(len(e.get(k) or "") for kept in self.kept.values() for e in kept["edits"] for k in ("before", "after"))
            why = now["why"] if now.get("why") in (OUTSIDE, HIDDEN) else BIG if used > MAX_ANSWER else ""
            if not why and all(shown(e) is None for e in edits):
                why = now.get("why") or UNSEEN
            if why:
                edits = [{"p": path, "k": edits[-1]["k"]}]
            self.kept[path] = {"edits": [{k: v for k, v in e.items() if k != "snap"} for e in edits], "why": why}
            self.files[path] = summary(path, edits, why)
        self.dirty.clear()

    def saved(self) -> dict[str, Any]:
        """Det, der gemmes med svaret. Selve teksterne ligger i en fil for sig."""
        try:
            if self.waiting:
                self._settle()
            if self.unsaved and (self.files or self.id):
                self.id = self.id or f"{time.strftime('%y%m%d')}-{secrets.token_hex(6)}"
                write(self.id, {"cwd": self.cwd, "files": self.kept})
                self.unsaved = False
        except Exception as exc:
            print(f"[AI-CLI-Hub] Ændringerne kunne ikke gemmes: {exc!r}", flush=True)
        return {"changed": {"id": self.id, "files": list(self.files.values())}} if self.files else {}


# --- Agenternes egne samtalefiler ---

def _tail(path: Path | None, *needles: bytes, size: int = 30_000_000) -> list[dict[str, Any]]:
    """De linjer i en samtalefil, der nævner noget af det, der ledes efter."""
    out = []
    try:
        if not path:
            return []
        with path.open("rb") as fh:
            fh.seek(max(0, path.stat().st_size - size))
            for raw in fh:
                if any(n in raw for n in needles):
                    try:
                        out.append(json.loads(raw))
                    except ValueError:
                        continue
    except OSError:
        pass
    return [x for x in out if isinstance(x, dict)]


def gemini_log(session: str) -> Path | None:
    if not re.fullmatch(r"[\w-]+", session):
        return None
    logs = [h / "antigravity-cli/brain" / session / ".system_generated/logs" for h in accounts.homes("agy")]
    # Den ene udgave skærer lange tekster over.
    return next((p for d in logs for n in ("transcript_full.jsonl", "transcript.jsonl") if (p := d / n).exists()), None)


def gemini_calls(path: Path | None) -> dict[str, tuple[str, Any, str]]:
    """Hvert værktøj for sig: navn, det, det fik, og det, det svarede. Trinnene efter en besked er dens værktøjer i samme rækkefølge."""
    lines = {int(x.get("step_index") or 0): x for x in _tail(path, b'"tool_calls"', b"starting at line", size=200_000_000)}
    return {
        str(at + 1 + n): (str(c.get("name")), c.get("args"), str(lines.get(at + 1 + n, {}).get("content") or ""))
        for at, line in lines.items() for n, c in enumerate(line.get("tool_calls") or ())
    }


def codex_log(provider: str, session: str) -> Path | None:
    from app import ollama_manager

    homes = [ollama_manager.CODEX_HOME] if provider == "ollama" else [accounts.home(provider), accounts.guest_home(provider)]
    return next((p for h in homes for p in (h / "sessions").glob(f"*/*/*/*{session}.jsonl")), None) if re.fullmatch(r"[\w-]+", session) else None


def codex_changes(path: Path | None, since: float = 0) -> list[dict[str, Any]]:
    found = [line.get("payload") or {} for line in _tail(path, b'"FileChange"')]
    return [p["item"] for p in found if (p.get("item") or {}).get("type") == "FileChange" and float(p.get("completed_at_ms") or time.time() * 1000) >= since * 1000]


# --- Gemte ændringer ---

def _file(rec: str) -> Path | None:
    return STORE / f"{rec}.json.gz" if re.fullmatch(r"\d{6}-[0-9a-f]{12}", rec) else None


_swept = 0.0


def write(rec: str, data: dict[str, Any]) -> None:
    path = _file(rec)
    if not path:
        return
    STORE.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".ny")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:
        fh.write(gzip.compress(json.dumps(data, ensure_ascii=False).encode("utf-8", errors="surrogatepass"), 5))
    tmp.replace(path)
    _sweep()


def load(rec: str) -> dict[str, Any] | None:
    path = _file(rec)
    try:
        return json.loads(gzip.decompress(path.read_bytes())) if path else None
    except (OSError, ValueError, EOFError):
        return None


def _sweep() -> None:
    """En gang om dagen: de ældste ændringer slettes, når de er for gamle, eller der er for mange."""
    global _swept
    if time.time() - _swept < 86400:
        return
    _swept = time.time()
    room = MAX_STORE
    for path in sorted(STORE.glob("*.json.gz"), reverse=True):
        st = path.stat()
        room -= st.st_size
        if room < 0 or time.time() - st.st_mtime > MAX_AGE:
            path.unlink(missing_ok=True)


def forget(chat: dict[str, Any], others: Iterable[Path]) -> None:
    """Når en samtale slettes. En kopi af samtalen kan stadig bruge de samme ændringer."""
    mine = {str((m.get("changed") or {}).get("id") or "") for m in chat.get("messages") or ()} - {""}
    if not mine or chat.get("part_of"):
        return
    for other in others:
        try:
            text = other.read_text(encoding="utf-8")
        except OSError:
            continue
        mine = {i for i in mine if i not in text}
    for rec in mine:
        if path := _file(rec):
            path.unlink(missing_ok=True)


# --- Et svar, som siden viser det ---

def _sources(chat: dict[str, Any]) -> list[tuple[str, Path]]:
    from app.history_manager import _resolve_source_file

    out = [found] if (found := _resolve_source_file(chat)) else []
    for uid in chat.get("owned_uids") or ():
        provider, _, sid = str(uid).partition(":")
        if provider.startswith("claude") and re.fullmatch(r"[\w-]+", sid):
            home = accounts.home(provider)
            out += [(provider, p) for p in (home / "projects").glob(f"*/{sid}.jsonl")]
        elif provider.startswith("codex") and (log := codex_log(provider, sid)):
            out.append((provider, log))
        elif accounts.is_agy(provider) and (log := gemini_log(sid)):
            out.append((provider, log))
    return list(dict.fromkeys(out))


def told_by_log(provider: str, path: Path, ids: set[str]) -> list[Edit]:
    """Ændringerne fra de nævnte trin i en samtalefil, i den rækkefølge de skete."""
    out: list[Edit] = []
    if provider.startswith("claude"):
        for ev in _tail(path, b"toolUseResult", size=200_000_000):
            blocks = (ev.get("message") or {}).get("content")
            if isinstance(blocks, list) and any(isinstance(b, dict) and b.get("tool_use_id") in ids for b in blocks) and (e := claude_edit(ev.get("toolUseResult"))):
                out.append(e)
    elif provider.startswith("codex"):
        for item in codex_changes(path):
            if item.get("id") in ids:
                out += codex_edits(item.get("changes"))
    elif accounts.is_agy(provider):
        calls = gemini_calls(gemini_log(path.parts[-4]) or path)
        out += [e for i in sorted(ids & calls.keys(), key=int) if (e := gemini_edit(*calls[i]))]
    return out


def answer(chat: dict[str, Any], message_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Filerne i et svar: {sti: {edits, why}}. Et svar kan bestå af flere beskeder i træk."""
    cwd = str(chat.get("cwd") or "")
    ordered: dict[str, dict[str, Any]] = {}

    def put(path: str, edits: list[Edit], why: str = "") -> None:
        full = os.path.normpath(path if path.startswith("/") else os.path.join(cwd, path))
        have = ordered.pop(full, None)
        if have:
            edits, why = merge([*have["edits"], *edits]), why or have.get("why", "")
        ordered[full] = {"edits": edits, "why": why}

    for m in chat.get("messages") or ():
        if m.get("id") not in message_ids:
            continue
        changed = m.get("changed") or {}
        if changed.get("id"):
            record = load(changed["id"])
            for f in changed.get("files") or ():
                kept = ((record or {}).get("files") or {}).get(f["p"])
                put(f["p"], *((kept["edits"], kept.get("why", "")) if kept else ([{"p": f["p"], "k": f.get("k", "update")}], GONE)))
        elif changed.get("src"):
            ids, told = set(changed["src"]), []
            for provider, path in _sources(chat):
                if told := told_by_log(provider, path, ids):
                    break
            groups = {p: merge(resolve(e, {})) for p, e in by_path(told).items()}
            for f in changed.get("files") or ():
                edits = groups.get(f["p"])
                put(f["p"], edits or [{"p": f["p"], "k": f.get("k", "update")}], "" if edits else GONE)
        else:
            for path in old_paths(m):
                put(path, [{"p": path, "k": "update"}], OLD)
    for path, entry in ordered.items():
        if not entry["why"] and not allowed(path, cwd):
            entry.update(why=refusal(path))
        if not entry["why"] and brief(entry["edits"]):
            entry.update(why=BRIEF)
        if not entry["why"] and all(shown(e) is None for e in entry["edits"]):
            entry.update(why=UNSEEN)
    return ordered


def old_paths(m: dict[str, Any]) -> list[str]:
    """Svar fra før ændringer blev gemt: kun filernes navne står i trinene."""
    steps = [s for p in m.get("parts") or () for s in p.get("steps") or ()] or m.get("work") or ()
    return list(dict.fromkeys(str(s.get("detail")) for s in steps if s.get("kind") == "edit" and not s.get("bad") and str(s.get("detail") or "").startswith("/")))


def mark(text: str | None) -> str:
    return "" if text is None else hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()[:24]


def undo_state(path: str, entry: dict[str, Any], cwd: str) -> tuple[str, str]:
    """Kan ændringen fortrydes? ("ja" | "gjort" | "nej", forklaring)"""
    edits, file = entry["edits"], allowed(path, cwd)
    if entry["why"] == BRIEF:
        return "nej", "Filen fandtes heller ikke før svaret."
    if entry["why"]:
        return "nej", "Hubben ved ikke, hvordan filen så ud før."
    if not file:
        return "nej", refusal(path)
    if len(edits) > 1:
        return "nej", "Filen blev også ændret af noget andet, mens agenten arbejdede. Den kan ikke sættes tilbage uden at miste det."
    if "before" not in edits[0] or "after" not in edits[0]:
        return "nej", "Hubben ved ikke, hvordan hele filen så ud før."
    if edits[0]["before"] == edits[0]["after"]:
        return "nej", "Filen endte, som den var før."
    if edits[0].get("from"):
        return "nej", "Filen har også fået et nyt navn. Bed agenten om at sætte den tilbage."
    if Path(path).is_symlink():
        return "nej", "Filen er en genvej til en anden fil."
    try:
        now = read(file)
    except Unreadable as exc:
        return "nej", str(exc)
    if now == edits[0]["after"]:
        return "ja", ""
    if now == edits[0]["before"]:
        return "gjort", "Ændringen er fortrudt. Filen er, som den var før."
    return "nej", "Filen findes ikke længere." if now is None else "Filen er ændret igen, siden agenten var færdig. Den kan ikke sættes tilbage uden at miste det nye."


CHANGED = "Filen er lige blevet ændret af noget andet."


def _still(name: str, folder: int, now: bytes) -> None:
    """Indholdet skal være det, der blev vist. En genvej følges ikke."""
    try:
        with open(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=folder), "rb") as fh:
            same = fh.read(len(now) + 1) == now
    except FileNotFoundError:
        same = False
    if not same:
        raise ValueError(CHANGED)


def _create(name: str, folder: int, text: bytes, mode: int | None) -> None:
    """En slettet fil kommer igen. Er der kommet en anden med samme navn, røres den ikke."""
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666 if mode is None else 0o600, dir_fd=folder)
    try:
        with open(fd, "wb") as fh:
            fh.write(text)
            fh.flush()
            if mode is not None:
                os.fchmod(fd, mode & 0o777)
    except OSError:
        os.unlink(name, dir_fd=folder)
        raise


def _copy_rights(old: int, new: int) -> None:
    """Ejer, adgangslister og rettigheder. Fejler, hvis de ikke kan blive de samme."""
    st, st_new = os.fstat(old), os.fstat(new)
    if (st.st_uid, st.st_gid) != (st_new.st_uid, st_new.st_gid):
        os.fchown(new, st.st_uid, st.st_gid)
    try:
        attrs = os.listxattr(old)
    except OSError:  # drevet kender dem ikke
        attrs = []
    for attr in attrs:
        os.setxattr(new, attr, os.getxattr(old, attr))
    os.fchmod(new, stat.S_IMODE(st.st_mode))


def _swap(name: str, folder: int, now: bytes, before: bytes) -> None:
    """Den gamle tekst skrives færdig i en ny fil ved siden af, som så tager navnet på én gang."""
    tmp = f".aihub-{secrets.token_hex(8)}.ny"
    # Åbnes også til at skrive, så en skrivebeskyttet fil forbliver beskyttet.
    with open(os.open(name, os.O_RDWR | os.O_NOFOLLOW, dir_fd=folder), "r+b", buffering=0) as old:
        try:
            if os.fstat(old.fileno()).st_nlink > 1:
                raise PermissionError(errno.EPERM, "Filen har flere navne")  # gribes herunder: så rettes i selve filen, og alle navnene følger med
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder), "wb") as fh:
                fh.write(before)
                fh.flush()
                _copy_rights(old.fileno(), fh.fileno())
                os.fsync(fh.fileno())
            _still(name, folder, now)
            os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOTSUP):
                raise
            # Ejeren kan ikke bevares i en ny fil, eller mappen er låst. Så rettes der i selve filen.
            _still(name, folder, now)
            _overwrite(old, now, before)
        finally:
            try:
                os.unlink(tmp, dir_fd=folder)
            except FileNotFoundError:
                pass


def _overwrite(fh: Any, now: bytes, before: bytes) -> None:
    """Pladsen sikres først, og går det galt undervejs, kommer det, der stod, tilbage."""
    def put(text: bytes) -> None:
        at = 0
        while at < len(text):
            at += os.pwrite(fh.fileno(), text[at:], at)
        os.ftruncate(fh.fileno(), len(text))

    try:
        if len(before) > len(now):
            os.posix_fallocate(fh.fileno(), 0, len(before))
        put(before)
    except OSError:
        put(now)
        raise


def undo(path: str, entry: dict[str, Any], cwd: str, seen: str, exact: bool = False) -> None:
    """Sætter én fil tilbage. Den læses igen, lige før den skiftes ud, så andres ændringer ikke bliver overskrevet.

    exact: stien må ikke gå gennem en genvej."""
    state, why = undo_state(path, entry, cwd)
    if state != "ja":
        raise ValueError(why)
    edit, file = entry["edits"][0], allowed(path, cwd)
    if exact and str(file) != path:
        raise ValueError(CHANGED)
    if mark(edit["after"]) != seen or not file:
        raise ValueError("Det viste er ikke længere det nyeste. Luk visningen, og åbn den igen.")
    now, before = (None if edit[k] is None else edit[k].encode("utf-8") for k in ("after", "before"))
    try:
        folder = os.open(file.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # Er mappen i mellemtiden blevet en genvej til et andet sted, peger den ikke længere på sig selv.
            if os.readlink(f"/proc/self/fd/{folder}") != str(file.parent):
                raise ValueError(CHANGED)
            if now is None:
                _create(file.name, folder, before, edit.get("mode"))
            elif before is None:
                _still(file.name, folder, now)
                os.unlink(file.name, dir_fd=folder)
            else:
                _swap(file.name, folder, now, before)
        finally:
            os.close(folder)
    except OSError as exc:
        say = {errno.EACCES: "Filen kan ikke skrives. Hubben har ikke lov til at ændre den.", errno.ENOSPC: "Der er ikke plads på drevet. Filen er ikke ændret.", errno.EEXIST: CHANGED, errno.ELOOP: CHANGED}
        say[errno.EPERM], say[errno.EDQUOT] = say[errno.EACCES], say[errno.ENOSPC]
        raise ValueError(say.get(exc.errno) or f"Filen kunne ikke sættes tilbage: {exc.strerror}") from exc


# --- Til siden ---

def _rows(rows: list[str], room: int) -> list[Any]:
    """Linjer til siden. Meget lange linjer skæres til omkring det sted, der er ændret."""
    out: list[Any] = []
    rows = [r for r in rows if r[:1] != "\\"][:room]
    for i, row in enumerate(rows):
        text = row[1:].removesuffix("\r")
        if len(text) <= MAX_LINE:
            out.append(row[:1] + text)
            continue
        other = next((r[1:] for r in (rows[i + 1:i + 2] if row[:1] == "-" else rows[i - 1:i] if i and row[:1] == "+" else ()) if r[:1] in "+-" and r[:1] != row[:1]), None)
        start = max(0, len(os.path.commonprefix([text, other])) - 80) if other is not None else 0
        start = start if start > 40 else 0
        out.append([row[:1] + text[start:start + MAX_LINE], start, max(0, len(text) - start - MAX_LINE)])
    return out


def view(edits: list[Edit], why: str = "") -> dict[str, Any]:
    """Én fils ændringer, klar til at tegne. Er teksten med, kan de uændrede stykker foldes ud på siden."""
    room, parts, cut = MAX_ROWS, [], 0
    for e in [] if why else edits:
        hunks = []
        for h in shown(e) or ():
            total = sum(r[:1] != "\\" for r in h["r"])
            if room > 0:
                hunks.append({"o": h["o"], "n": h["n"], "r": _rows(h["r"], room)})
            cut += max(0, total - max(0, room))
            room -= total
        parts.append(hunks)
    after = edits[-1].get("after") if len(edits) == 1 and not why else None
    return {"why": why, "parts": parts, "cut": cut, "text": after if after is not None and len(after) <= 600_000 else None}


def _chat(chat_id: str) -> dict[str, Any]:
    from app.chat_manager import load_chat

    if chat := load_chat(chat_id):
        return chat
    raise HTTPException(status_code=404, detail="Samtalen findes ikke")


def _ids(chat: dict[str, Any], m: str) -> list[str]:
    """Beskederne, der spørges til. "alle" er hele samtalen."""
    return [str(x.get("id")) for x in chat.get("messages") or () if x.get("id")] if m == "alle" else m.split(",")


def _entry(chat_id: str, m: str, path: str) -> tuple[dict[str, Any], dict[str, Any]]:
    chat = _chat(chat_id)
    entry = answer(chat, _ids(chat, m)).get(path)
    if not entry:
        raise HTTPException(status_code=404, detail="Filen er ikke en del af svaret")
    return chat, entry


@router.get("/api/changes/answer")
async def api_answer(chat: str, m: str, _user: str = Depends(get_current_user)):
    def work() -> dict[str, Any]:
        c = _chat(chat)
        cwd = str(c.get("cwd") or "")
        ids = _ids(c, m)
        files = answer(c, ids)
        ran = any(s.get("kind") == "command" for x in c.get("messages") or () if x.get("id") in ids for p in x.get("parts") or ({"steps": x.get("work")},) for s in p.get("steps") or ())
        return {"cwd": cwd, "repo": in_repo(cwd), "commands": ran, "more": max(0, len(files) - MAX_FILES), "files": [{**summary(p, e["edits"], e["why"]), "why": e["why"]} for p, e in list(files.items())[:MAX_FILES]]}

    return await asyncio.to_thread(work)


@router.get("/api/changes/answer/file")
async def api_answer_file(chat: str, m: str, path: str, _user: str = Depends(get_current_user)):
    def work() -> dict[str, Any]:
        c, entry = _entry(chat, m, path)
        state, reason = undo_state(path, entry, str(c.get("cwd") or ""))
        last = entry["edits"][-1]
        return {**view(entry["edits"], entry["why"]), "undo": state, "reason": reason, "mark": mark(last.get("after")), "from": last.get("from", "")}

    return await asyncio.to_thread(work)


class UndoBody(BaseModel):
    chat: str
    m: str
    path: str
    mark: str = ""


@router.post("/api/changes/undo")
async def api_undo(body: UndoBody, _user: str = Depends(get_current_user)):
    def work() -> dict[str, Any]:
        from app.chat_manager import is_running

        c, entry = _entry(body.chat, body.m, body.path)
        if is_running(body.chat):
            raise HTTPException(status_code=409, detail="Agenten arbejder stadig. Vent, til svaret er færdigt.")
        try:
            undo(body.path, entry, str(c.get("cwd") or ""), body.mark)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return {"ok": True}

    return await asyncio.to_thread(work)


# --- Hele projektet lige nu (git) ---

def _git(cwd: str, *args: str) -> bytes | None:
    """Læser kun. Intet fra projektets egne git-indstillinger får lov at køre programmer."""
    try:
        proc = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "core.quotepath=off", "--no-pager", *args],
            cwd=cwd, capture_output=True, timeout=20, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def in_repo(cwd: str) -> bool:
    return cwd.startswith("/") and os.path.isdir(cwd) and (_git(cwd, "rev-parse", "--is-inside-work-tree") or b"").strip() == b"true"


def project(cwd: str) -> dict[str, Any]:
    if not in_repo(cwd):
        return {"cwd": cwd, "repo": False, "files": []}
    base = "HEAD" if _git(cwd, "rev-parse", "--verify", "-q", "HEAD") else "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # et projekt uden gemte udgaver
    look = ("diff", base, "--relative", "--no-renames", "--no-ext-diff", "--no-textconv", "-z")
    files: dict[str, dict[str, Any]] = {}
    names = iter((_git(cwd, *look, "--name-status", "--", ".") or b"").split(b"\0"))
    for kind, name in zip(names, names):
        path = os.path.join(cwd, os.fsdecode(name))
        files[path] = {"p": path, "k": {b"A": "add", b"D": "delete"}.get(kind, "update"), "a": None, "d": None}
    for row in (_git(cwd, *look, "--numstat", "--", ".") or b"").split(b"\0"):
        plus, _, rest = row.partition(b"\t")
        minus, _, name = rest.partition(b"\t")
        if plus.isdigit() and minus.isdigit() and (hit := files.get(os.path.join(cwd, os.fsdecode(name)))):
            hit.update(a=int(plus), d=int(minus))
    fresh = [os.path.join(cwd, os.fsdecode(n)) for n in (_git(cwd, "ls-files", "--others", "--exclude-standard", "-z", "--", ".") or b"").split(b"\0") if n]
    for path in fresh[:MAX_FILES]:
        files[path] = {"p": path, "k": "add", "a": _lines(path, cwd), "d": 0}
    total = len(files) + len(fresh[MAX_FILES:])
    branch = (_git(cwd, "branch", "--show-current") or b"").decode(errors="replace").strip()
    return {"cwd": cwd, "repo": True, "branch": branch, "more": max(0, total - MAX_FILES), "files": [files[p] for p in sorted(files)][:MAX_FILES]}


def _lines(path: str, cwd: str) -> int | None:
    try:
        file = allowed(path, cwd)
        text = read(file) if file else None
        return None if text is None else len(text.splitlines())
    except Unreadable:
        return None


def project_file(cwd: str, path: str) -> dict[str, Any]:
    file = allowed(path, cwd)
    if not file or not in_repo(cwd) or not Path(path).is_relative_to(cwd) or ".." in Path(path).parts:
        return view([{"p": path, "k": "update"}], refusal(path))
    try:
        after = None if Path(path).is_symlink() else read(file)
        old = _git(cwd, "show", "--no-textconv", f"HEAD:./{Path(path).relative_to(cwd)}")
        before = None if old is None else text_of(old)
        if before is None and after is None:
            raise Unreadable("Filen findes ikke længere.")
        if before == after and (mode := re.search(rb"mode change \d+ => \d{3}(\d)", _git(cwd, "--literal-pathspecs", "diff", "HEAD", "--summary", "--no-renames", "--no-ext-diff", "--no-textconv", "--", path) or b"")):
            raise Unreadable(f"Filen kan {'nu' if int(mode[1]) & 1 else 'ikke længere'} køres som et program. Indholdet er det samme.")
    except Unreadable as exc:
        return view([{"p": path, "k": "update"}], str(exc))
    return view([{"p": path, "k": "update", "before": before, "after": after}])


@router.get("/api/changes/project")
async def api_project(cwd: str, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(project, cwd)


@router.get("/api/changes/project/file")
async def api_project_file(cwd: str, path: str, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(project_file, cwd, path)
