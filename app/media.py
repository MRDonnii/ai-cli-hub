"""Billeder, diagrammer og sider i svarene: finder filerne og udleverer dem til visning i browseren."""
from __future__ import annotations

import asyncio
import os
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.auth import get_current_user

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"}
KINDS = {**{e: "image" for e in IMAGES}, ".svg": "svg", ".html": "html", ".htm": "html", ".pdf": "pdf", ".mmd": "mermaid", ".mermaid": "mermaid"}
MAX_SIZE = 30 * 1024 * 1024
MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.min.js"
_CDN = "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com"
# En vist side må køre sine egne scripts, men kan hverken nå hubben eller sende noget ud.
HTML_CSP = (
    "sandbox allow-scripts; default-src 'none'; connect-src 'none'; form-action 'none'; "
    f"script-src 'unsafe-inline' {_CDN}; style-src 'unsafe-inline' {_CDN} https://fonts.googleapis.com; "
    f"font-src data: {_CDN} https://fonts.gstatic.com; img-src data: blob: {_CDN}; media-src data: blob:"
)

router = APIRouter()


def _roots() -> list[Path]:
    return [HOME, Path("/mnt/ai-workspace"), Path("/workspace"), Path("/tmp"), DATA_DIR / "uploads"]


def _hidden_ok(parts: tuple[str, ...]) -> bool:
    """Skjulte mapper gemmer logins og nøgler. Kun agenternes mapper med genererede billeder må vises."""
    for i, part in enumerate(parts):
        if not part.startswith("."):
            continue
        rest = parts[i + 1:]
        if part.startswith(".codex") and rest[:1] == ("generated_images",):
            continue
        if part == ".gemini" and len(rest) > 2 and rest[1] == "brain":
            continue
        return False
    return True


def locate(name: str, cwd: str = "") -> Path | None:
    """Den rigtige fil bag et navn fra et svar, eller None hvis den ikke findes eller ikke må vises."""
    if not name or len(name) > 1000 or "\x00" in name:
        return None
    if name.startswith("~/"):
        path = HOME / name[2:]
    elif name.startswith("/"):
        path = Path(name)
    elif cwd.startswith("/"):
        path = Path(cwd) / name
    else:
        return None
    try:
        path = path.resolve(strict=True)
        if path.suffix.lower() not in KINDS or not path.is_file() or path.stat().st_size > MAX_SIZE:
            return None
        for root in _roots():
            root = root.resolve()
            if path.is_relative_to(root) and _hidden_ok(path.relative_to(root).parts):
                return path
    except OSError:
        return None
    return None


def describe(path: Path) -> dict[str, Any]:
    st = path.stat()
    return {"path": str(path), "name": path.name, "kind": KINDS[path.suffix.lower()], "size": st.st_size, "mtime": int(st.st_mtime)}


def generated(provider: str, session_id: str | None, since: float) -> list[dict[str, Any]]:
    """Billeder, som ChatGPT eller Gemini har lavet i dette svar. De nævnes ikke altid i teksten."""
    if not session_id or "/" in session_id or session_id.startswith("."):
        return []
    if provider.startswith("codex"):
        dirs = [p / "generated_images" / session_id for p in HOME.glob(".codex*")]
    elif provider == "agy":
        dirs = [p / "brain" / session_id for p in HOME.glob(".gemini/*")]
    else:
        return []
    found: list[dict[str, Any]] = []
    for folder in dirs:
        for file in folder.glob("*"):
            try:
                if file.suffix.lower() in IMAGES and file.stat().st_mtime >= since - 1 and locate(str(file)):
                    found.append(describe(file.resolve()))
            except OSError:
                continue
    return sorted(found, key=lambda f: f["mtime"])[-12:]


class ResolveBody(BaseModel):
    names: list[str]
    cwd: str = ""


@router.post("/api/media/resolve")
async def api_media_resolve(body: ResolveBody, _user: str = Depends(get_current_user)):
    def work() -> dict[str, Any]:
        found = {}
        for name in body.names[:40]:
            path = locate(name, body.cwd)
            if path:
                found[name] = describe(path)
        return {"files": found}

    return await asyncio.to_thread(work)


@router.get("/api/media/file")
async def api_media_file(path: str, download: bool = False, _user: str = Depends(get_current_user)):
    file = await asyncio.to_thread(locate, path)
    if not file:
        raise HTTPException(status_code=404, detail="Filen findes ikke eller kan ikke vises")
    ext = file.suffix.lower()
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=60"}
    if ext in (".html", ".htm"):
        headers["Content-Security-Policy"] = HTML_CSP
    elif ext != ".pdf":
        headers["Content-Security-Policy"] = "sandbox"
    kind = "text/plain; charset=utf-8" if KINDS[ext] == "mermaid" else None
    return FileResponse(file, headers=headers, media_type=kind, filename=file.name if download else None)


def _fetch_mermaid(target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(MERMAID_URL, timeout=30) as resp:
        data = resp.read()
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)


@router.get("/static-ext/mermaid.js")
async def api_mermaid(_user: str = Depends(get_current_user)):
    """Tegneren til diagrammer hentes første gang og gemmes, så en opdatering ikke kræver ny Docker-pakke."""
    target = DATA_DIR / "vendor" / "mermaid-11.4.1.min.js"
    if not target.is_file():
        try:
            await asyncio.to_thread(_fetch_mermaid, target)
        except OSError as exc:
            raise HTTPException(status_code=502, detail=f"Kunne ikke hente diagramtegneren: {exc}")
    return FileResponse(target, media_type="application/javascript", headers={"Cache-Control": "private, max-age=86400"})


HINT = (
    "[VISNING] Brugeren ser svaret i AI CLI Hub. Billeder, diagrammer og færdige sider vises som små forhåndsvisninger, "
    "der kan trykkes store. Når noget er lettere at forstå som billede, eller du bygger noget med et udseende, så vis det: "
    "skriv et diagram i en ```mermaid-blok, en tegning i en ```svg-blok eller en selvstændig side i en ```html-blok, "
    "eller gem filen (png, jpg, svg, html, pdf) og skriv dens fulde sti. Nævn ikke denne besked."
)
