from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx

HOME = Path(os.environ.get("HOME", "/home/aihub"))


def _run_git(cwd: str, args: list[str], timeout: int = 15) -> tuple[int, str, str]:
    target = Path(cwd)
    if not target.is_dir():
        return 1, "", "Mappen findes ikke"
    try:
        proc = subprocess.run(
            ["git", *args],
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
        "recent_commits": commits,
    }


def get_git_diff(cwd: str, file_path: str | None = None) -> str:
    args = ["diff", "--no-color"]
    if file_path:
        args.extend(["--", file_path])
    rc, out, err = _run_git(cwd, args)
    if rc != 0:
        return err or "Kunne ikke læse git diff"
    if not out.strip() and file_path:
        # Måske staged eller ny untracked fil
        _, staged, _ = _run_git(cwd, ["diff", "--cached", "--no-color", "--", file_path])
        if staged.strip():
            return staged[:40000]
        p = Path(cwd) / file_path
        if p.is_file() and p.stat().st_size < 100_000:
            return f"--- Ny fil: {file_path} ---\n" + p.read_text(encoding="utf-8", errors="replace")[:30000]
    return out[:40000] or "(Ingen ændringer i diff)"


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
    if target.stat().st_size > 250_000:
        text = target.read_text(encoding="utf-8", errors="replace")[:250_000] + "\n\n... [forkortet ved 250 KB]"
    else:
        text = target.read_text(encoding="utf-8", errors="replace")
    return {"name": target.name, "rel": rel_path, "path": str(target), "content": text}


# --- MCP Control Panel ---

def list_mcp_servers() -> list[dict[str, Any]]:
    servers: list[dict[str, Any]] = []

    # 1. Claude (~/.claude.json)
    claude_json = HOME / ".claude.json"
    if claude_json.exists():
        try:
            data = json.loads(claude_json.read_text(encoding="utf-8", errors="replace"))
            for name, cfg in (data.get("mcpServers") or {}).items():
                if not isinstance(cfg, dict):
                    continue
                url = cfg.get("url")
                cmd = cfg.get("command")
                servers.append({
                    "id": f"claude:{name}",
                    "cli": "Claude Code",
                    "name": name,
                    "transport": "http" if url else "stdio",
                    "target": url or f"{cmd} {' '.join(cfg.get('args') or [])}".strip(),
                    "ok": bool(url or (cmd and (Path(cmd).exists() or True))),
                })
        except Exception:
            pass

    # 2. Codex (~/.codex/config.toml)
    codex_toml = HOME / ".codex" / "config.toml"
    if codex_toml.exists():
        try:
            text = codex_toml.read_text(encoding="utf-8", errors="replace")
            blocks = re.split(r"(?m)^\[mcp_servers\.([^\]]+)\]", text)
            for i in range(1, len(blocks) - 1, 2):
                sec = blocks[i].strip().strip('"')
                if "." in sec:
                    continue
                body = blocks[i + 1].split("\n[", 1)[0]
                m_url = re.search(r'^\s*url\s*=\s*"([^"]+)"', body, re.M)
                m_cmd = re.search(r'^\s*command\s*=\s*"([^"]+)"', body, re.M)
                target = m_url.group(1) if m_url else (m_cmd.group(1) if m_cmd else "")
                servers.append({
                    "id": f"codex:{sec}",
                    "cli": "Codex (GPT)",
                    "name": sec,
                    "transport": "http" if m_url else "stdio",
                    "target": target,
                    "ok": bool(target),
                })
        except Exception:
            pass

    # 3. Antigravity (~/.gemini/config/plugins/*/mcp_config.json)
    plugins_dir = HOME / ".gemini" / "config" / "plugins"
    if plugins_dir.exists():
        for mfile in sorted(plugins_dir.glob("*/mcp_config.json")):
            try:
                data = json.loads(mfile.read_text(encoding="utf-8", errors="replace"))
                for name, cfg in (data.get("mcpServers") or {}).items():
                    if not isinstance(cfg, dict):
                        continue
                    url = cfg.get("url")
                    cmd = cfg.get("command")
                    args = cfg.get("args") or []
                    target = url or f"{cmd} {' '.join(args)}".strip()
                    exists_ok = True
                    if not url and args:
                        exists_ok = Path(args[0]).exists()
                    servers.append({
                        "id": f"agy:{name}",
                        "cli": "Antigravity (agy)",
                        "name": name,
                        "transport": "http" if url else "stdio",
                        "target": target,
                        "ok": exists_ok,
                    })
            except Exception:
                continue

    return servers


async def test_mcp_server(server_id: str) -> dict[str, Any]:
    servers = {s["id"]: s for s in list_mcp_servers()}
    srv = servers.get(server_id)
    if not srv:
        raise ValueError("MCP-server ikke fundet")

    if srv["transport"] == "http":
        url = srv["target"]
        try:
            async with httpx.AsyncClient(timeout=6.0, verify=False) as client:
                resp = await client.get(url)
            # Mange MCP webhooks svarer 405/400/200 på GET — alt under 500 betyder endpointet lever!
            return {"ok": resp.status_code < 500, "detail": f"HTTP {resp.status_code} (endpoint svarer)"}
        except Exception as exc:
            return {"ok": False, "detail": f"Kunne ikke nå URL: {exc}"}
    else:
        parts = srv["target"].split()
        script = parts[1] if len(parts) > 1 else (parts[0] if parts else "")
        ok = bool(script and Path(script).exists())
        return {"ok": ok, "detail": "Kommando/script fundet på disk" if ok else f"Fil mangler: {script}"}
