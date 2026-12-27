"""Navne og projekter hentet fra Claude, GPT (Codex) og Google (Antigravity), så hubben viser det samme som de andre apps."""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from app import accounts, filer, plain_text

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
CLAUDE_RC_DIR = HOME / ".config" / "claude-rc"
AGY_DIR = HOME / ".gemini" / "antigravity-cli"
AGY_PROJECTS_DIR = HOME / ".gemini" / "config" / "projects"
TITLES_FILE = DATA_DIR / "claude_titles.json"
HIDDEN_FILE = DATA_DIR / "sync_hidden.json"

# Kontoer, der ikke bruges mere, skal ikke give projekter.
_SKIP_RC_ACCOUNTS: set[str] = set()
_COLORS = ("#38bdf8", "#a78bfa", "#34d399", "#f59e0b", "#f472b6", "#22d3ee", "#fb7185", "#a3e635", "#818cf8", "#2dd4bf", "#fbbf24", "#c084fc", "#94a3b8")
_lock = threading.RLock()


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# --- Skjulte elementer: det, brugeren sletter i hubben, må ikke komme igen ved næste synkronisering ---

def hidden() -> dict[str, list[str]]:
    d = filer.read(HIDDEN_FILE, {})  # ikke som tom, når den er ødelagt: så ville alt det slettede blive hentet ind igen
    return {"uids": list(d.get("uids") or []), "projects": list(d.get("projects") or [])}


def hide(kind: str, keys: list[str]) -> None:
    clean = {k for k in keys if k}
    if not clean:
        return
    with _lock, filer.edit(HIDDEN_FILE, {}) as d:
        cur = list(d.get(kind) or [])
        merged = sorted(set(cur) | clean)
        if merged != cur:
            d[kind] = merged


def unhide(kind: str, keys: list[str]) -> None:
    drop = set(keys)
    if not drop:
        return
    with _lock, filer.edit(HIDDEN_FILE, {}) as d:
        cur = list(d.get(kind) or [])
        left = [k for k in cur if k not in drop]
        if left != cur:
            d[kind] = left


# --- Titler ---

_OSC_TITLE = re.compile(r"\x1b\]8;[^;\x07\x1b]*;https://claude\.ai/code/(session_[A-Za-z0-9]+)[^\x07\x1b]*(?:\x07|\x1b\\)([^\x07\x1b\r\n]{1,200})")
_seen_mtime: dict[str, float] = {}


def claude_titles() -> dict[str, str]:
    """Titler fra Claude-appen pr. samtale-id.

    Remote Control viser titlen på hver aktiv samtale på sin skærm sammen med appens id, og
    ~/.claude/sessions kobler det id til samtalefilen. Begge dele gemmes, så navnet bliver husket.
    """
    with _lock:
        state = _read_json(TITLES_FILE, {})
        links: dict[str, str] = dict(state.get("links") or {})
        titles: dict[str, str] = dict(state.get("titles") or {})
        known: dict[str, str] = dict(state.get("known") or {})
        before = json.dumps([links, titles], sort_keys=True)
        seen_paths: set[str] = set()
        for base in accounts.homes("claude"):
            for f in (base / "sessions").glob("*.json"):
                try:
                    mt = f.stat().st_mtime
                except OSError:
                    continue
                seen_paths.add(str(f))
                if _seen_mtime.get(str(f)) == mt:
                    continue
                d = _read_json(f, None)
                if isinstance(d, dict):
                    _seen_mtime[str(f)] = mt
                    if d.get("sessionId") and d.get("bridgeSessionId"):
                        links[str(d["sessionId"])] = str(d["bridgeSessionId"])
        for f in sorted((DATA_DIR / "logs").glob("claude-*.log"), key=lambda p: p.name):
            try:
                st = f.stat()
            except OSError:
                continue
            seen_paths.add(str(f))
            if _seen_mtime.get(str(f)) == st.st_mtime:
                continue
            try:
                _seen_mtime[str(f)] = st.st_mtime
                with f.open("rb") as fh:
                    fh.seek(max(0, st.st_size - 200_000))
                    text = fh.read().decode("utf-8", errors="replace")
            except OSError:
                continue
            for sess, title in _OSC_TITLE.findall(text):
                if title.strip():
                    titles[sess] = title.strip()
        for gone in [k for k in _seen_mtime if k not in seen_paths]:
            del _seen_mtime[gone]
        if json.dumps([links, titles], sort_keys=True) != before:
            _write_json(TITLES_FILE, {"links": links, "titles": titles, "known": known})
        out = dict(known)
        out.update({sid: titles[sess] for sid, sess in links.items() if titles.get(sess)})
        return out


def codex_threads(base: Path) -> dict[str, dict[str, Any]]:
    """Navn, arkivstatus og oprindelse pr. GPT-samtale."""
    out: dict[str, dict[str, Any]] = {}
    dbs = sorted(base.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    for db in dbs:
        try:
            with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)) as con:
                cols = {r[1] for r in con.execute("pragma table_info(threads)")}
                name = "name" if "name" in cols else "''"
                for tid, nm, archived, source in con.execute(f"select id, {name}, archived, source from threads"):
                    out[str(tid)] = {"title": (nm or "").strip(), "archived": bool(archived), "source": str(source or "")}
        except Exception:
            continue  # fx en ny, tom database lige efter en opdatering af Codex
        if out:
            break
    try:
        for line in (base / "session_index.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("id") and str(d.get("thread_name") or "").strip():
                entry = out.setdefault(str(d["id"]), {"title": "", "archived": False, "source": ""})
                entry["title"] = str(d["thread_name"]).strip()
    except OSError:
        pass
    return out


def clean_title(text: str) -> str:
    """Første linje af det, brugeren selv skrev. Hubbens og Codex' egne indledninger springes over."""
    t = (text or "").strip()
    t = plain_text.clean(t) or t
    if t.startswith("# Files mentioned by the user") or t.startswith("# Files pasted by the user"):
        m = re.search(r"^## My request for Codex:?\s*(.+)", t, re.S | re.M)
        if m:
            t = m.group(1).strip()
    while t.startswith(("[AKTIVE SKILLS", "[VEDHÆFTEDE FILER")) and "\n\n" in t:
        t = t.split("\n\n", 1)[1].strip()
    if t.startswith("[KONTEKST FRA SAMME OPGAVE"):
        m = re.search(r"^### Bruger:\s*\n(.+)", t, re.M)
        t = m.group(1).strip() if m else ""
    for line in t.splitlines():
        line = line.strip().lstrip("#").strip()
        if line and not line.startswith("<"):
            return line[:90].strip()
    return ""


# --- Projekter ---

def _uri_path(uri: str) -> str:
    return unquote(uri[7:]) if uri.startswith("file://") else ""


def _env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def source_projects() -> list[dict[str, Any]]:
    """Alle projekter i de tre apps: nøgle, navn og mapper."""
    found: list[dict[str, Any]] = []
    for f in sorted(CLAUDE_RC_DIR.glob("*.env")):
        env = _env(f)
        account = env.get("RC_ACCOUNT", "")
        if account in _SKIP_RC_ACCOUNTS:
            continue
        name = re.sub(r"\s*\([^()]*\)\s*$", "", env.get("RC_NAME", f.stem).split("·")[0]).strip()
        found.append({"key": f"claude:{f.stem}", "name": name, "roots": [env.get("RC_DIR", "")]})
    for base, tag in accounts.codex_tags():
        dbs = sorted(base.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not dbs:
            continue
        try:
            with contextlib.closing(sqlite3.connect(f"file:{dbs[0]}?mode=ro", uri=True, timeout=2)) as con:
                roots: dict[str, list[str]] = {}
                for pid, path in con.execute("select project_id, path from project_roots order by position"):
                    roots.setdefault(str(pid), []).append(str(path))
                for pid, name in con.execute("select id, name from projects order by position"):
                    found.append({"key": f"{tag}:{pid}", "name": str(name).strip(), "roots": roots.get(str(pid), [])})
        except Exception:
            continue
    google: list[dict[str, Any]] = []
    for f in AGY_PROJECTS_DIR.glob("*.json"):
        d = _read_json(f, {})
        if not d.get("id") or not d.get("name") or d.get("sidecar") or d["id"] == "default-cli-project":
            continue
        res = (d.get("projectResources") or {}).get("resources") or []
        google.append({"key": f"google:{d['id']}", "name": str(d["name"]).strip(), "roots": [p for p in (_uri_path(str(r.get("folderUri") or "")) for r in res) if p]})
    found.extend(sorted(google, key=lambda p: p["name"].casefold()))
    return [p for p in found if p["name"]]


def project_key_for_path(cwd: str, prefix: str, projects: list[dict[str, Any]]) -> str:
    """Projektet i den samme app, hvis mappe samtalen ligger i (den mest præcise mappe vinder)."""
    best, size = "", -1
    for p in projects:
        if not p["key"].startswith(prefix + ":"):
            continue
        for root in p["roots"]:
            root = root.rstrip("/")
            if root and (cwd == root or cwd.startswith(root + "/")) and len(root) > size:
                best, size = p["key"], len(root)
    return best


def project_for_folder(cwd: str, items: list[dict[str, Any]]) -> str:
    """Hubbens eget projekt, hvis mappe samtalen ligger i. Hjemmemappen og den fælles projektmappe siger intet om projektet."""
    best, size = "", 0
    for p in items:
        root = str(p.get("cwd") or "").rstrip("/")
        if not root or root in (str(HOME), str(HOME / "projects")):
            continue
        if (cwd == root or cwd.startswith(root + "/")) and len(root) > size:
            best, size = p["id"], len(root)
    return best


def drop_unused_defaults(used_ids: set[str]) -> None:
    """Hubbens egne standardprojekter fjernes, når de er tomme og ikke findes i de andre apps."""
    from app.chat_manager import DEFAULT_CHAT_PROJECTS, edit_chat_projects

    defaults = {(d["id"], d["name"]) for d in DEFAULT_CHAT_PROJECTS}
    with _lock, edit_chat_projects() as items:
        if not any(i.get("sources") for i in items):
            return
        keep = [i for i in items if i.get("sources") or i["id"] in used_ids or (i["id"], i["name"]) not in defaults or i.get("instructions")]
        items[:] = keep


def sync_projects(projects: list[dict[str, Any]]) -> dict[str, str]:
    """Opretter og omdøber projekter i hubben, så de svarer til de andre apps. Returnerer nøgle -> projekt-id."""
    from app.chat_manager import edit_chat_projects

    groups: list[dict[str, Any]] = []
    for p in projects:
        fold = p["name"].casefold()
        root = p["roots"][0] if len(p["roots"]) == 1 else ""
        # Samme navn er samme projekt. Et projekt, der bare hedder det samme som sin mappe, hører til mappens projekt.
        hit = next((g for g in groups if g["name"].casefold() == fold), None)
        if not hit and root and fold == Path(root).name.casefold():
            hit = next((g for g in groups if g["roots"][:1] == [root]), None) or next((g for g in groups if root in g["roots"]), None)
        if hit:
            hit["keys"].append(p["key"])
            hit["roots"] += [r for r in p["roots"] if r not in hit["roots"]]
        else:
            groups.append({"name": p["name"], "keys": [p["key"]], "roots": list(p["roots"])})

    with _lock, edit_chat_projects() as items:
        skip = set(hidden()["projects"])
        excluded_cwds = {str(HOME).rstrip("/"), str(HOME / "projects").rstrip("/")}
        taken: set[str] = set()
        mapping: dict[str, str] = {}
        for g in groups:
            visible_keys = [k for k in g["keys"] if k not in skip]
            if not visible_keys:
                continue
            free = [i for i in items if i["id"] not in taken]
            roots_norm = {
                (str(r).rstrip("/") or "/")
                for r in g["roots"]
                if str(r).strip() and (str(r).rstrip("/") or "/") not in excluded_cwds
            }
            item = next((i for i in free if set(i.get("sources") or []) & set(visible_keys)), None) \
                or next((i for i in free if i["name"].casefold() == g["name"].casefold()), None) \
                or next((i for i in free if not i.get("sources") and (str(i.get("cwd") or "").rstrip("/") or "/") in roots_norm), None)
            cwd = next(((str(r).rstrip("/") or "/") for r in g["roots"] if r and Path(r).is_dir()), "")
            if item is None:
                base = re.sub(r"[^a-z0-9-]+", "-", g["name"].lower()).strip("-")[:24] or "projekt"
                pid, n = base, 2
                while any(i["id"] == pid for i in items):
                    pid, n = f"{base}-{n}", n + 1
                used = {i.get("color") for i in items}
                color = next((c for c in _COLORS if c not in used), _COLORS[len(items) % len(_COLORS)])
                item = {"id": pid, "name": g["name"], "icon": "📁", "color": color, "cwd": cwd or str(HOME / "projects"), "instructions": ""}
                items.append(item)
            elif item.get("source_name", item["name"] if item.get("sources") else None) in (None, item["name"]):
                # Følg navnet i de andre apps, medmindre brugeren selv har givet projektet et andet navn her.
                item["name"] = g["name"]
            item["source_name"] = g["name"]
            item["sources"] = sorted(visible_keys)
            taken.add(item["id"])
            mapping.update({k: item["id"] for k in visible_keys})
        return mapping
