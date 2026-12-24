"""Brugerens egne forbindelser på Oversigten, gemt i DATA_DIR/links.json.

Har installationen ikke gemt noget endnu, bruges miljøvariablen AI_HUB_LINKS som start.
Hubben kalder kun http/https, følger ikke omdirigeringer, og svaret er kun sandt eller falsk."""
from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app import filer, guests
from app.auth import get_current_user

FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "links.json"
MAX_LINKS = 30
MAX_NAME = 80
MAX_URL = 500
TIMEOUT = 2.0
_LOCK = threading.RLock()

router = APIRouter()


def _only_owner(request: Request, user: str = Depends(get_current_user)) -> str:
    if guests.current(request):
        raise HTTPException(status_code=403, detail="Kun hubbens ejer")
    return user


def _clean(name: Any, url: Any) -> dict[str, str]:
    """Renser og tjekker ét link. Kun http og https med gyldig værtsadresse tillades."""
    clean_name = str(name or "").strip()
    clean_url = str(url or "").strip()
    if not clean_name:
        raise ValueError("Skriv et navn.")
    if len(clean_name) > MAX_NAME:
        raise ValueError(f"Navnet må højst være {MAX_NAME} tegn.")
    if not clean_url or len(clean_url) > MAX_URL or any(c.isspace() or ord(c) < 32 for c in clean_url):
        raise ValueError("Adressen er ikke gyldig.")
    parsed = urlsplit(clean_url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("Adressen skal begynde med http:// eller https://.")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Portnummeret i adressen er ikke gyldigt.") from exc
    return {"name": clean_name, "url": clean_url}


def _parse_list(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            out.append(_clean(item.get("name"), item.get("url")))
        except ValueError:
            continue
        if len(out) >= MAX_LINKS:
            break
    return out


def _from_env() -> list[dict[str, str]]:
    raw = os.environ.get("AI_HUB_LINKS", "").strip()
    if not raw:
        return []
    try:
        return _parse_list(json.loads(raw))
    except ValueError:
        return []


def load() -> list[dict[str, str]]:
    """Læser gemte forbindelser. Mangler filen, bruges AI_HUB_LINKS som start."""
    with _LOCK:
        if not FILE.exists():
            return _from_env()
        return _parse_list(filer.read(FILE, {}).get("links"))


def save(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Gemmer listen atomisk i /data, så den ikke bliver halv ved en afbrydelse."""
    if len(items) > MAX_LINKS:
        raise ValueError(f"Der kan højst gemmes {MAX_LINKS} forbindelser.")
    cleaned = [_clean(item.get("name"), item.get("url")) for item in items]
    with _LOCK:
        filer.write(FILE, {"links": cleaned})
    return cleaned


async def _probe(client: httpx.AsyncClient, url: str) -> bool:
    """Kalder kun http/https uden at følge omdirigeringer. Returnerer kun om tjenesten svarer."""
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return False
    try:
        resp = await client.head(url)
        # Nogle enkle webtjenester afviser HEAD med 501; prøv GET uden at hente indholdet.
        if resp.status_code == 501:
            async with client.stream("GET", url) as resp2:
                return resp2.status_code < 500
        return resp.status_code < 500
    except (httpx.HTTPError, OSError, ValueError, TimeoutError):
        return False


async def check_all() -> list[dict[str, Any]]:
    try:
        items = load()
    except filer.FilFejl:  # siden siger det selv
        return []
    if not items:
        return []
    sem = asyncio.Semaphore(8)

    async def one(client: httpx.AsyncClient, item: dict[str, str]) -> dict[str, Any]:
        async with sem:
            ok = await _probe(client, item["url"])
        return {"name": item["name"], "url": item["url"], "ok": bool(ok)}

    # Lokale tjenester bruger ofte egne certifikater; vi sender intet følsomt og læser ikke svaret.
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(TIMEOUT, connect=1.5),
        follow_redirects=False,
        verify=False,
        trust_env=False,
    ) as client:
        return list(await asyncio.gather(*(one(client, item) for item in items)))


class LinkItem(BaseModel):
    name: str
    url: str


class LinksBody(BaseModel):
    links: list[LinkItem]


@router.get("/api/links")
def api_links_get(_user: str = Depends(_only_owner)):
    return {"links": load()}


@router.put("/api/links")
def api_links_put(body: LinksBody, _user: str = Depends(_only_owner)):
    try:
        saved = save([item.model_dump() for item in body.links])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"links": saved}
