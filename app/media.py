"""Billeder, diagrammer og sider i svarene: finder filerne og udleverer dem til visning i browseren."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import secrets
import struct
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import accounts
from app.auth import get_current_user

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"}
KINDS = {**{e: "image" for e in IMAGES}, ".svg": "svg", ".html": "html", ".htm": "html", ".pdf": "pdf", ".mmd": "mermaid", ".mermaid": "mermaid"}
MAX_SIZE = 30 * 1024 * 1024
MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@11.17.2/dist/mermaid.min.js"
MERMAID_SHA256 = "581ed7d74bd9048d0e3a91363927d72ef22942d7722546b27f7cc29e35390eb8"  # som i pakken fra npm
_CDN = "https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com"
# En vist side må køre sine egne scripts, men kan hverken nå hubben eller sende noget ud.
HTML_CSP = (
    "sandbox allow-scripts; default-src 'none'; connect-src 'none'; form-action 'none'; "
    f"script-src 'unsafe-inline' {_CDN}; style-src 'unsafe-inline' {_CDN} https://fonts.googleapis.com; "
    f"font-src data: {_CDN} https://fonts.gstatic.com; img-src data: blob: {_CDN}; media-src data: blob:"
)

# Stram CSP for PDF-visninger (blokerer scripts, netværk og formularer, men tillader browserens egen PDF-fremviser).
PDF_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'none'; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'; object-src 'self'"

router = APIRouter()


def _roots() -> list[Path]:
    return [HOME, Path("/mnt/ai-workspace"), Path("/workspace"), DATA_DIR / "uploads"]


ROOMS = Path(os.environ.get("AI_HUB_ROOMS_DIR", "/tmp/proeverum"))  # programmer på prøve. Det, de skriver, må ikke vises som hubbens
TMP = Path("/tmp")


def loose(path: Path) -> bool:
    """Et billede eller en side, agenten har lagt direkte i /tmp eller i Claudes egen kladdemappe dér, og som er hubbens egen fil. `path` er den rigtige sti."""
    try:
        tmp, rooms = TMP.resolve(), ROOMS.resolve()
        if not path.is_relative_to(tmp) or path.is_relative_to(rooms) or path.lstat().st_uid != os.getuid():
            return False
        parts = path.relative_to(tmp).parts
        return not any(p.startswith(".") for p in parts) and (len(parts) == 1 or (len(parts) > 1 and parts[0] == f"claude-{os.getuid()}"))
    except OSError:
        return False


def _hidden_ok(parts: tuple[str, ...]) -> bool:
    """Skjulte mapper gemmer logins og nøgler. Kun agenternes mapper med genererede billeder må vises."""
    for i, part in enumerate(parts):
        if not part.startswith("."):
            continue
        rest = parts[i + 1:]
        if part.startswith(".codex") and rest[:1] == ("generated_images",):
            continue
        if (part == ".gemini" or part.startswith(".agy-konto-")) and len(rest) > 2 and rest[1] == "brain":
            continue
        return False
    return True


def locate(name: str, cwd: str = "", kinds: dict[str, str] = KINDS) -> Path | None:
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
        if path.suffix.lower() not in kinds or not path.is_file() or path.stat().st_size > MAX_SIZE:
            return None
        if path.is_relative_to(ROOMS.resolve()):
            return None
        if loose(path):
            return path
        for root in _roots():
            root = root.resolve()
            if path.is_relative_to(root) and _hidden_ok(path.relative_to(root).parts):
                return path
    except OSError:
        return None
    return None


def _pixels(path: Path) -> tuple[int, int] | None:
    """Et billedes mål læst i filens hoved, så siden kan holde pladsen fri, mens det hentes."""
    try:
        with path.open("rb") as f:
            head = f.read(256 * 1024)
        if head.startswith(b"\x89PNG"):
            return struct.unpack(">II", head[16:24])
        if head.startswith(b"GIF8"):
            return struct.unpack("<HH", head[6:10])
        if head[8:15] == b"WEBPVP8":
            if head[15:16] == b"X":
                return 1 + int.from_bytes(head[24:27], "little"), 1 + int.from_bytes(head[27:30], "little")
            if head[15:16] == b"L":
                bits = int.from_bytes(head[21:25], "little")
                return 1 + (bits & 0x3FFF), 1 + (bits >> 14 & 0x3FFF)
            return tuple(n & 0x3FFF for n in struct.unpack("<HH", head[26:30]))
        if head.startswith(b"\xff\xd8"):
            at, turned = 2, False
            while at + 9 < len(head) and head[at] == 0xFF:
                mark, length = head[at + 1], int.from_bytes(head[at + 2:at + 4], "big")
                if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", head[at + 5:at + 9])
                    return (h, w) if turned else (w, h)
                if mark == 0xE1:  # telefonbilleder gemmes ofte liggende med besked om at dreje dem
                    block = head[at + 4:at + 2 + length]
                    for tag, byte in ((b"\x01\x12\x00\x03\x00\x00\x00\x01", 9), (b"\x12\x01\x03\x00\x01\x00\x00\x00", 8)):
                        hit = block.find(tag)
                        if hit >= 0:
                            turned = block[hit + byte:hit + byte + 1] in (b"\x05", b"\x06", b"\x07", b"\x08")
                at += 2 + length
    except (OSError, struct.error):
        pass
    return None


def describe(path: Path) -> dict[str, Any]:
    st = path.stat()
    found = {"path": str(path), "name": path.name, "kind": KINDS.get(path.suffix.lower(), "text"), "size": st.st_size, "mtime": int(st.st_mtime)}
    size = _pixels(path) if found["kind"] == "image" else None
    if size and all(size):
        found["w"], found["h"] = size
    return found


def generated(provider: str, session_id: str | None, since: float) -> list[dict[str, Any]]:
    """Billeder, som ChatGPT eller Gemini har lavet i dette svar. De nævnes ikke altid i teksten."""
    if not session_id or "/" in session_id or session_id.startswith("."):
        return []
    if provider.startswith("codex"):
        dirs = [p / "generated_images" / session_id for p in HOME.glob(".codex*")]
    elif accounts.is_agy(provider):
        dirs = [p / "brain" / session_id for p in [*HOME.glob(".gemini/*"), *HOME.glob(".agy-konto-*/*")]]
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


def _store(file: Path, data: bytes) -> None:
    """Gemmer på én gang. To, der gemmer det samme samtidig, skriver i hver sin fil."""
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(f"{file.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(file)
    finally:
        tmp.unlink(missing_ok=True)


PICTURES = DATA_DIR / "uploads" / "fra-appen"


def pictures(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Billeder, brugeren har sendt i Claude-appen. De ligger inde i samtalefilen og gemmes her, så siden kan vise dem."""
    found = []
    for b in blocks:
        src = b.get("source") if b.get("type") == "image" else None
        if not isinstance(src, dict) or src.get("type") != "base64":
            continue
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}.get(str(src.get("media_type")))
        data = str(src.get("data") or "")
        if not ext or not data:
            continue
        file = PICTURES / f"{hashlib.sha256(data.encode()).hexdigest()[:24]}{ext}"
        try:
            if not file.exists():
                _store(file, base64.b64decode(data))
        except (OSError, ValueError):
            continue
        found.append({"name": f"Billede{ext}", "path": str(file), "is_image": True, "size": file.stat().st_size, "url": f"/api/media/file?path={quote(str(file))}"})
    return found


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
    elif ext == ".pdf":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox" if download else PDF_CSP
    else:
        headers["Content-Security-Policy"] = "sandbox"
    kind = "text/plain; charset=utf-8" if KINDS[ext] == "mermaid" else None
    return FileResponse(file, headers=headers, media_type=kind, filename=file.name if download else None)


def _fetch_mermaid(target: Path) -> None:
    with urllib.request.urlopen(MERMAID_URL, timeout=30) as resp:
        data = resp.read()
    if hashlib.sha256(data).hexdigest() != MERMAID_SHA256:
        raise OSError("filen er ikke den, den skal være")
    _store(target, data)
    for old in target.parent.glob("mermaid-*.min.js"):  # de gamle udgaver har kendte huller
        if old != target:
            old.unlink(missing_ok=True)


@router.get("/static-ext/mermaid.js")
async def api_mermaid(_user: str = Depends(get_current_user)):
    """Tegneren til diagrammer hentes første gang og gemmes, så en opdatering ikke kræver ny Docker-pakke."""
    target = DATA_DIR / "vendor" / "mermaid-11.17.2.min.js"
    if not target.is_file():
        try:
            await asyncio.to_thread(_fetch_mermaid, target)
        except OSError as exc:
            raise HTTPException(status_code=502, detail=f"Kunne ikke hente diagramtegneren: {exc}")
    return FileResponse(target, media_type="application/javascript", headers={"Cache-Control": "private, max-age=86400"})


HINT = (
    "Brugeren ser svaret i AI CLI Hub. Billeder, diagrammer og færdige sider vises som små forhåndsvisninger, "
    "der kan trykkes store. Når noget er lettere at forstå som billede, eller du bygger noget med et udseende, så vis det: "
    "skriv et diagram i en ```mermaid-blok, en tegning i en ```svg-blok eller en selvstændig side i en ```html-blok, "
    "eller gem filen (png, jpg, svg, html, pdf) og skriv dens fulde sti. "
    "Når du har søgt efter udstyr, varer, steder eller andet, der kan ses, så vis altid de vigtigste fund med billede: "
    "skriv hvert fund på sin egen linje som ![navn](https://adressen-på-siden-om-netop-det). Hubben henter selv billedet fra siden og laver et kort med billede og link, "
    "så du skal ikke lede efter billedets adresse. Brug kun sider, du har fundet i søgningen, helst producentens eller en butiks side om netop den vare, aldrig en manual, en forside eller en oversigt, og højst 8. "
    "Skriv også links til kilderne og prisen, når du kender den. "
    "Er der en fil, brugeren skal hente, så link direkte til selve filen og ikke kun til siden om den, ét link pr. linje: [Mac med Apple-chip](https://…/app.dmg). Det bliver til en knap. "
    "Tjek først, at linket virker. "
    "Brugeren følger med i, hvem der arbejder på hvad. Giv derfor hver hjælper, hvert hold og hver kommando en kort beskrivelse på brugerens sprog i almindelige ord, "
    "som siger, hvad der bliver lavet, f.eks. »Retter knappen til at hente filer«. "
    "Skal en anden udbyder (ChatGPT, Gemini, Claude) hjælpe med en del af opgaven, så start den med kommandoen udbyder og ikke direkte. Så kan brugeren se den arbejde (udbyder help). "
    "Skal du prøve et program, en server eller en side, så brug kommandoen proeverum, som kører det inde i hubben, også med browser og skærmbilleder (proeverum help). "
    "Skal det være på en rigtig Windows eller Linux, eller kræver det Docker, så brug testmaskine. Start aldrig selv containere på serveren til prøver. Nævn ikke denne oplysning."
)


def control_hint(pc: bool, browser: bool, usb: bool = False) -> str:
    """Følger med beskeden, når der er noget at styre. Ikke en del af HINT, for den er fast, og et skift dér ville starte Claude forfra."""
    ways = [text for on, text in ((pc, "se og styre brugerens computer med kommandoen pc (pc help)"), (usb, "bruge en ESP32, et USB-drev eller en anden USB-enhed, som brugeren sætter i sin computer, med kommandoen usb (usb help)"),
                                 (browser, "se og styre brugerens browser med kommandoen browser (browser help)")) if on]
    return ways and (f"Du kan {' og '.join(ways)}. Brug det kun, når brugeren beder om det, eller opgaven kræver det. Brugeren skal sige ja på selve enheden. "
                     "Læs hjælpen, før du begynder. Nævn ikke denne oplysning.") or ""


# Samme vej som control_hint. Ejerens huskeliste (todo.py).
HUSK = (
    "Beder brugeren dig om at huske noget, minde om noget eller holde styr på en opgave, så læg det i Puls med kommandoen husk "
    "(husk tilføj \"titel\" --tid 'ÅÅÅÅ-MM-DD TT:MM', husk help). Tilføj aldrig noget på eget initiativ. Nævn ikke denne oplysning."
)

# Samme vej som control_hint: med beskeden, så et skift ikke starter Claude forfra.
HELPERS = (
    "Sætter du hjælpere i gang (også i Workflow), så vælg selv den mindste model, der kan løse hver enkelts opgave. Opus kun til den sværeste del, og aldrig Fable, "
    "medmindre brugeren beder om den. Brug få hjælpere med smalle opgaver. Afprøv det, en hjælper afleverer: fejler løsningen en prøve to gange, retter den i ring, "
    "eller viser kontrollen, at den er forkert, så giv opgaven til Opus sammen med det, der er prøvet, i stedet for et tredje forsøg. Nævn ikke denne oplysning."
)
# Claude har et felt til beskrivelsen. De andre skal vide, hvor de skal skrive den. Går samme vej som control_hint.
DESCRIBE = {
    "codex": "Brugeren kan kun følge med gennem dine beskrivelser. Begynd derfor hver kommando med en linje på formen `# Tjekker om serveren svarer`: hvad du gør og hvorfor, "
             "på brugerens sprog og uden fagord. Skriv også en kort sætning til brugeren, hver gang du går i gang med noget nyt. Nævn ikke denne oplysning.",
    "agy": "Brugeren kan kun følge med gennem dine beskrivelser. Skriv derfor altid toolSummary på brugerens sprog og uden fagord, så den siger, hvad du gør og hvorfor, f.eks. »Tjekker om serveren svarer«. "
           "Skriv også en kort sætning til brugeren, hver gang du går i gang med noget nyt. Nævn ikke denne oplysning.",
}
HELPERS_OFF = "Brugeren har nu valgt, at hjælpere bruger samme model som samtalen. Det tidligere om valg af model til hjælpere gælder ikke længere. Nævn ikke denne oplysning."
