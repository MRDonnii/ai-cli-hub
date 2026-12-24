from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

HOME = Path(os.environ.get("HOME", "/home/aihub"))


def _run_git(cwd: str, args: list[str], timeout: int = 15) -> tuple[int, str, str]:
    target = Path(cwd)
    if not target.is_dir():
        return 1, "", "Mappen findes ikke"
    try:
        proc = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", *args],  # ellers kan projektets egne indstillinger starte et program, bare ved at man ser på det
            cwd=str(target),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except Exception as exc:
        return 1, "", str(exc)


def get_git_status(cwd: str) -> dict[str, Any]:
    rc, top, _ = _run_git(cwd, ["rev-parse", "--show-toplevel"])
    if rc != 0:
        return {"is_repo": False, "cwd": cwd, "branch": None, "files": [], "ahead": 0, "behind": 0}

    _, branch, _ = _run_git(cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
    _, porcelain, _ = _run_git(cwd, ["status", "--porcelain=v1", "-b"])

    files: list[dict[str, str]] = []
    ahead = 0
    behind = 0
    for idx, line in enumerate(porcelain.splitlines()):
        if idx == 0 and line.startswith("##"):
            ma = re.search(r"ahead (\d+)", line)
            mb = re.search(r"behind (\d+)", line)
            if ma:
                ahead = int(ma.group(1))
            if mb:
                behind = int(mb.group(1))
            continue
        if len(line) >= 4:
            status = line[:2].strip() or "M"
            fpath = line[3:].strip()
            files.append({"status": status, "path": fpath})

    _, log_out, _ = _run_git(cwd, ["log", "-n", "5", "--pretty=format:%h|%s|%cr"])
    commits = []
    for ln in log_out.splitlines():
        parts = ln.split("|", 2)
        if len(parts) == 3:
            commits.append({"hash": parts[0], "subject": parts[1], "when": parts[2]})

    return {
        "is_repo": True,
        "root": top.strip(),
        "cwd": cwd,
        "branch": branch.strip(),
        "ahead": ahead,
        "behind": behind,
        "files": files[:150],
        "files_total": len(files),  # der gemmes altid det hele, også det, der ikke er plads til her
        "recent_commits": commits,
    }


def git_commit_and_push(cwd: str, message: str, push: bool = False) -> dict[str, Any]:
    msg = message.strip()
    if not msg:
        raise ValueError("Commit-besked må ikke være tom")
    rc_add, _, err_add = _run_git(cwd, ["add", "-A"])
    if rc_add != 0:
        raise RuntimeError(f"git add fejlede: {err_add}")
    rc_c, out_c, err_c = _run_git(cwd, ["commit", "-m", msg])
    if rc_c != 0:
        raise RuntimeError(f"git commit fejlede: {(err_c or out_c).strip()}")
    push_out = ""
    if push:
        rc_p, out_p, err_p = _run_git(cwd, ["push"], timeout=30)
        if rc_p != 0:
            raise RuntimeError(f"Commit OK, men git push fejlede: {(err_p or out_p).strip()}")
        push_out = (out_p or err_p).strip()
    return {"ok": True, "commit": out_c.strip(), "push": push_out}


# --- File Browser & Code Viewer ---

def list_directory_entries(cwd: str, subpath: str = "") -> dict[str, Any]:
    base = Path(cwd).resolve()
    target = (base / subpath).resolve() if subpath else base
    if base != target and base not in target.parents:
        raise ValueError("Ugyldig sti")
    if not target.is_dir():
        raise FileNotFoundError("Mappen findes ikke")

    entries: list[dict[str, Any]] = []
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.name in skip:
            continue
        rel = str(child.relative_to(base))
        try:
            sz = child.stat().st_size if child.is_file() else 0
        except OSError:
            sz = 0
        entries.append({
            "name": child.name,
            "rel": rel,
            "is_dir": child.is_dir(),
            "size": sz,
        })
    parent_rel = "" if target == base else str(target.parent.relative_to(base))
    if parent_rel == ".":
        parent_rel = ""
    return {
        "cwd": str(base),
        "subpath": "" if target == base else str(target.relative_to(base)),
        "parent": parent_rel,
        "entries": entries[:250],
    }


def read_project_file(cwd: str, rel_path: str) -> dict[str, Any]:
    base = Path(cwd).resolve()
    target = (base / rel_path).resolve()
    if base not in target.parents or not target.is_file():
        raise FileNotFoundError("Fil findes ikke")
    with target.open("rb") as f:  # en stor logfil må ikke fylde hele hukommelsen
        got = f.read(250_001)
    text = got[:250_000].decode("utf-8", "replace") + ("\n\n... [forkortet ved 250 KB]" if len(got) > 250_000 else "")
    return {"name": target.name, "rel": rel_path, "path": str(target), "content": text}


# --- MCP Control Panel ---

_SECRET = re.compile(r"key|token|secret|passw|auth|bearer|credential|header", re.I)


def _hide(target: str) -> str:
    """Listen vises på skærmen, så nøgler i adresser og kommandoer dækkes til."""
    out: list[str] = []
    for word in target.split():
        if re.match(r"https?://", word):
            url = urlsplit(word)
            path = "/".join("***" if len(part) > 24 else part for part in url.path.split("/"))  # nogle adresser har nøglen i selve stien
            query = "&".join(f"{q.partition('=')[0]}=***" for q in url.query.split("&")) if url.query else ""
            word = urlunsplit((url.scheme, url.netloc.rpartition("@")[2], path, query, ""))
        elif out and out[-1].startswith("-") and "=" not in out[-1] and _SECRET.search(out[-1]):
            word = "***"
        elif "=" in word and _SECRET.search(word.partition("=")[0]):
            word = f"{word.partition('=')[0]}=***"
        elif len(word) > 24 and re.fullmatch(r"[A-Za-z0-9_.\-]+", word) and re.search(r"\d", word) and re.search(r"[A-Za-z]", word):
            word = "***"  # ligner selv en nøgle
        out.append(word)
    return " ".join(out)


def _missing(cmd: str, args: list[str]) -> str:
    """Det, der mangler på disken, for at værktøjet kan starte. Tom, når alt er der."""
    if not cmd or not shutil.which(cmd):
        return cmd or "kommandoen"
    script = next((a for a in args if not a.startswith("-")), "")
    return script if script.startswith("/") and not Path(script).exists() else ""


def _mcp_servers() -> dict[str, dict[str, Any]]:
    """Værktøjerne, som de står i agenternes egne filer, med nøgler og det hele. Må ikke sendes til siden."""
    found: dict[str, dict[str, Any]] = {}

    def take(kind: str, cli: str, servers: Any) -> None:
        for name, cfg in (servers if isinstance(servers, dict) else {}).items():
            if isinstance(cfg, dict):
                found[f"{kind}:{name}"] = {
                    "cli": cli, "name": name, "url": str(cfg.get("url") or ""), "cmd": str(cfg.get("command") or ""),
                    "args": [str(a) for a in cfg.get("args") or []],
                    "headers": {str(k): str(v) for k, v in (cfg.get("headers") or cfg.get("http_headers") or {}).items()},
                }

    def read(file: Path, parse: Any) -> dict[str, Any]:
        try:
            return dict(parse(file.read_text(encoding="utf-8", errors="replace")))
        except (OSError, ValueError, TypeError):
            return {}

    take("claude", "Claude Code", read(HOME / ".claude.json", json.loads).get("mcpServers"))
    take("codex", "Codex (GPT)", read(HOME / ".codex" / "config.toml", tomllib.loads).get("mcp_servers"))
    for file in sorted((HOME / ".gemini" / "config" / "plugins").glob("*/mcp_config.json")):
        take("agy", "Antigravity (agy)", read(file, json.loads).get("mcpServers"))
    return found


def list_mcp_servers() -> list[dict[str, Any]]:
    return [{
        "id": sid, "cli": s["cli"], "name": s["name"], "transport": "http" if s["url"] else "stdio",
        "target": _hide(s["url"] or " ".join([s["cmd"], *s["args"]])), "ok": bool(s["url"]) or not _missing(s["cmd"], s["args"]),
    } for sid, s in _mcp_servers().items()]


async def test_mcp_server(server_id: str) -> dict[str, Any]:
    srv = (await asyncio.to_thread(_mcp_servers)).get(server_id)
    if not srv:
        raise ValueError("MCP-server ikke fundet")
    if not srv["url"]:
        gone = _missing(srv["cmd"], srv["args"])
        return {"ok": not gone, "detail": f"Mangler på serveren: {_hide(gone)}" if gone else "Programmet findes på serveren"}
    try:
        async with httpx.AsyncClient(timeout=6.0) as client, client.stream("GET", srv["url"], headers=srv["headers"]) as res:
            code = res.status_code  # kun svaret tæller. Nogle værktøjer holder linjen åben bagefter
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        if "CERTIFICATE_VERIFY_FAILED" in str(exc):
            return {"ok": False, "detail": "Certifikatet på adressen kan ikke godkendes, så forbindelsen er ikke sikker"}
        return {"ok": False, "detail": "Adressen svarer ikke"}
    if code in (401, 403):
        # Uden en nøgle i filen kan agenten være logget ind på sin egen måde, og det kan hubben ikke se
        return {"ok": not srv["headers"], "detail": "Nøglen blev afvist" if srv["headers"] else "Svarer, men kræver login. Hubben kan ikke se, om agenten er logget ind"}
    if code in (404, 410):
        return {"ok": False, "detail": "Der er ikke noget værktøj på adressen"}
    return {"ok": code < 500, "detail": "Svarer" if code < 500 else f"Svarer med en fejl ({code})"}  # 400, 405 og 406 er normale svar på et tomt kald
