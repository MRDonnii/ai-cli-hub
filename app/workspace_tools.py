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

from app import changes, media

HOME = Path(os.environ.get("HOME", "/home/aihub"))
_DENIED_NAMES = frozenset({
    "machine-secrets", "hub.env", "auth.json", "guests.json", "push_vapid.pem",
    "agent-bevis", "vm-key", ".ssh", ".claude", ".claude.json", ".codex",
    ".gemini", ".gnupg", ".aws", ".kube", ".docker", ".netrc",
})
_DENIED_PREFIXES = (".claude-", ".codex-", ".agy-konto-", "agent-bevis", "vm-key", "machine-secrets")


def _denied_roots() -> list[Path]:
    data_dir = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
    return [Path("/data").resolve(), data_dir.resolve(), media.ROOMS.resolve()]


def _project_folders() -> list[Path]:
    """Mapper, ejeren selv har valgt til et projekt eller en samtale. De kan ligge hvor som helst, fx på et andet drev."""
    from app import chat_manager  # den bruger selv mange af hubbens dele

    found: set[str] = set()
    try:
        found.update(str(p.get("cwd") or "") for p in chat_manager.list_chat_projects())
        found.update(str(c.get("cwd") or "") for c in chat_manager._list_rows())
    except Exception as exc:  # en ødelagt fil må ikke lukke for de almindelige mapper
        print(f"[AI-CLI-Hub] Projektmapperne kunne ikke læses: {exc}", flush=True)
    out = []
    for name in found:
        # Hele maskinen, eller en mappe lige under roden, er ikke et projekt.
        if not name.startswith("/") or "\x00" in name or len(Path(os.path.normpath(name)).parts) < 3:
            continue
        out.append(Path(name))
    return out


def _is_data_dir(path: Path) -> bool:
    """Hubbens datamappe kan også ses ad en anden vej (samme drev koblet på to steder)."""
    here = set()
    for d in _denied_roots()[:2]:
        try:
            st = d.stat()
            here.add((st.st_dev, st.st_ino))
        except OSError:
            continue
    for p in (path, *path.parents):
        try:
            st = p.stat()
        except OSError:
            continue
        if (st.st_dev, st.st_ino) in here:
            return True
    return False


def _roots_for(real: Path) -> list[Path]:
    """Den nærmeste mappe, stien må ligge i. Projektmapperne slås kun op, når de faste ikke er nok."""
    fixed = [r for r in _allowed_roots() if real == r or real.is_relative_to(r)]
    if fixed:
        return fixed
    denied = _denied_roots()
    found = []
    for folder in _project_folders():
        try:
            root = folder.resolve()
        except (OSError, RuntimeError):
            continue
        if any(root == d or root.is_relative_to(d) for d in denied) or any(_is_denied_part(p) for p in root.parts[1:]):
            continue
        if real == root or real.is_relative_to(root):
            found.append(root)
    return found


def _allowed_roots() -> list[Path]:
    denied = _denied_roots()
    roots: list[Path] = []
    for root in media._roots():
        try:
            real = root.resolve()
        except OSError:
            continue
        if any(real == d or real.is_relative_to(d) for d in denied):
            continue
        roots.append(real)
    return roots


def _is_denied_part(part: str) -> bool:
    low = part.lower()
    if low in _DENIED_NAMES or low.startswith(_DENIED_PREFIXES):
        return True
    return part.startswith(".") and not bool(changes._PLAIN_HIDDEN.fullmatch(part))


def _any_denied(parts: tuple[str, ...]) -> bool:
    """Claudes ekstra arbejdskopier ligger i projektets .claude/worktrees. De er almindelige projektmapper."""
    for i, part in enumerate(parts):
        if part == ".claude" and i > 0 and parts[i + 1:i + 2] == ("worktrees",) and len(parts) > i + 2:
            continue
        if _is_denied_part(part):
            return True
    return False


def _is_allowed_path(path: Path, *, base: Path | None = None, must_be_strictly_inside: bool = False) -> bool:
    if "\x00" in str(path):
        return False
    try:
        real = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    for denied in _denied_roots():
        if real == denied or real.is_relative_to(denied):
            return False
    if base is not None:
        if must_be_strictly_inside:
            if base not in real.parents:
                return False
        elif real != base and base not in real.parents:
            return False
    roots = _roots_for(real)
    if not roots or _is_data_dir(real):
        return False
    if _any_denied(real.relative_to(roots[0]).parts):
        return False
    if base is not None and real != base:
        try:
            base_rel_parts = path.relative_to(base).parts
            if _any_denied(base_rel_parts):
                return False
        except ValueError:
            pass
    return True


def _safe_dir(cwd: str) -> Path:
    if not cwd or "\x00" in cwd or not cwd.startswith("/"):
        raise ValueError("Ugyldig mappe")
    target = Path(cwd)
    if not _is_allowed_path(target):
        raise ValueError("Mappen ligger uden for tilladte mapper")
    real = target.resolve(strict=True)
    if not real.is_dir():
        raise FileNotFoundError("Mappen findes ikke")
    return real


# Det, git skal bruge fra ejerens egen opsætning: navnet på et commit, loginnet til GitHub og de mapper, der er godkendt.
_OWN_GIT = r"^(user\.|author\.|committer\.|credential\.|safe\.directory$|url\.|http\.|https\.|init\.|push\.|core\.(autocrlf|eol|sshcommand)$|filter\.lfs\.)"
_LOOKS = ("rev-parse", "status", "log")


def _git_config(target: Path, args: list[str], env: dict[str, str]) -> dict[str, str]:
    """Ejerens egne valg som miljø, uden at projektets egen opsætning kan starte et program, når man bare ser på det."""
    def ask(*what: str, env: dict[str, str]) -> list[tuple[str, str]]:
        try:
            out = subprocess.run(["git", "config", "--null", *what], cwd=str(target), capture_output=True, text=True, errors="replace", timeout=10, env=env).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        return [(k, v) for k, _, v in (row.partition("\n") for row in out.split("\0") if row)]

    def spell(rows: list[tuple[str, str]]) -> dict[str, str]:
        out = {"GIT_CONFIG_COUNT": str(len(rows))}
        for i, (k, v) in enumerate(rows):
            out[f"GIT_CONFIG_KEY_{i}"], out[f"GIT_CONFIG_VALUE_{i}"] = k, v
        return out

    mine = ask("--global", "--includes", "--get-regexp", _OWN_GIT, env={k: v for k, v in env.items() if k != "GIT_CONFIG_GLOBAL"})
    here = ask("--list", "--includes", env={**env, **spell(mine)})
    here = here[:len(here) - len(mine)] if mine and here[-len(mine):] == mine else here  # det, der er givet med, står sidst
    set_here = {k.lower() for k, _ in here}
    # Projektets eget navn og egne valg gælder over ejerens. Kun godkendte mapper og login kan have flere.
    rows = [(k, v) for k, v in mine if k.lower() not in set_here or k.lower().startswith(("safe.", "credential."))]
    if args[0] in _LOOKS:
        lfs = {v for k, v in mine if k.lower().startswith("filter.lfs.")}
        for k, v in here:
            if re.fullmatch(r"filter\..+\.(clean|smudge|process)", k, re.I | re.S) and v not in lfs:
                rows += [(k, ""), (f"{k.rpartition('.')[0]}.required", "false")]
    return spell(rows)


def _run_git(cwd: str, args: list[str], timeout: int = 15) -> tuple[int, str, str]:
    try:
        target = _safe_dir(cwd)
    except (ValueError, FileNotFoundError):
        return 1, "", "Ugyldig eller ikke-tilladt mappe"
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        **({"GIT_OPTIONAL_LOCKS": "0"} if args[0] in _LOOKS else {}),  # at kigge må ikke spærre for en agent, der gemmer imens
    }
    env.update(_git_config(target, args, env))
    try:
        proc = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],  # ellers kan projektets egne indstillinger starte et program, bare ved at man ser på det
            cwd=str(target),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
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

    _, log_out, _ = _run_git(cwd, ["log", "--no-show-signature", "-n", "5", "--pretty=format:%h|%s|%cr"])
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
    _safe_dir(cwd)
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
    base = _safe_dir(cwd)
    if "\x00" in subpath:
        raise ValueError("Ugyldig sti")
    raw_target = base / subpath if subpath else base
    try:
        target = raw_target.resolve(strict=True)
    except OSError:
        raise FileNotFoundError("Mappen findes ikke")
    if (base != target and base not in target.parents) or not _is_allowed_path(raw_target, base=base):
        raise ValueError("Ugyldig sti")
    if not target.is_dir():
        raise FileNotFoundError("Mappen findes ikke")

    entries: list[dict[str, Any]] = []
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.name in skip or _is_denied_part(child.name):
            continue
        if child.is_symlink() and not _is_allowed_path(child, base=base, must_be_strictly_inside=True):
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
    base = _safe_dir(cwd)
    if not rel_path or "\x00" in rel_path:
        raise FileNotFoundError("Fil findes ikke")
    raw_target = base / rel_path
    try:
        target = raw_target.resolve(strict=True)
    except OSError:
        raise FileNotFoundError("Fil findes ikke")
    if base not in target.parents or not target.is_file() or not _is_allowed_path(raw_target, base=base, must_be_strictly_inside=True):
        raise FileNotFoundError("Fil findes ikke")
    with target.open("rb") as f:  # en stor logfil må ikke fylde hele hukommelsen
        got = f.read(250_001)
    text = got[:250_000].decode("utf-8", "replace") + ("\n\n... [forkortet ved 250 KB]" if len(got) > 250_000 else "")
    return {"name": target.name, "rel": rel_path, "path": str(target), "content": text}


# --- MCP Control Panel ---

_SECRET = re.compile(r"key|token|secret|passw|pwd|auth|bearer|credential|header|cookie|session|private|signature|jwt|(?<![a-z])(?:sig|pat)(?![a-z])", re.I)
_KNOWN_TOKEN = re.compile(r"^(?:sk-[A-Za-z0-9_-]{8,}|(?:gh[pousr]|github_pat|xox[abp]|glpat|tskey|npm)_[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{8,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}\S*)$")
_USERINFO_RE = re.compile(r"^[^/\s:@]+:[^/\s@]*@")


def _looks_like_secret_token(word: str) -> bool:
    if _KNOWN_TOKEN.match(word):
        return True
    if "/" in word or len(word) < 16:
        return False
    if not re.fullmatch(r"[A-Za-z0-9_.\-+/=]+", word):
        return False
    has_digit = bool(re.search(r"\d", word))
    has_alpha = bool(re.search(r"[A-Za-z]", word))
    mixed_case = bool(re.search(r"[a-z]", word) and re.search(r"[A-Z]", word))
    return has_digit and has_alpha and (len(word) >= 20 or mixed_case)


def _hide(target: str) -> str:
    """Listen vises på skærmen, så nøgler i adresser og kommandoer dækkes til."""
    out: list[str] = []
    for word in target.split():
        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", word):
            url = urlsplit(word)
            netloc = url.netloc
            if "@" in netloc:
                netloc = f"***@{netloc.rpartition('@')[2]}"
            path = "/".join("***" if len(part) > 24 or (len(part) > 20 and re.search(r"\d", part) and re.search(r"[A-Za-z]", part)) else part for part in url.path.split("/"))  # nogle adresser har nøglen i selve stien
            query = "&".join(f"{q.partition('=')[0]}=***" for q in url.query.split("&")) if url.query else ""
            word = urlunsplit((url.scheme, netloc, path, query, ""))
        elif out and out[-1].startswith("-") and "=" not in out[-1] and _SECRET.search(out[-1]):
            word = "***"
        elif "=" in word and _SECRET.search(word.partition("=")[0]):
            word = f"{word.partition('=')[0]}=***"
        elif ":" in word and not word.startswith("/") and _SECRET.search(word.partition(":")[0]):
            word = f"{word.partition(':')[0]}:***"
        elif _USERINFO_RE.match(word):
            word = f"***@{word.rpartition('@')[2]}"
        elif _looks_like_secret_token(word):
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
    take("grok", "Grok (xAI)", read(HOME / ".grok" / "config.toml", tomllib.loads).get("mcp_servers"))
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
