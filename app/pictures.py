"""Billedet til et link i et svar: hentes fra selve siden, så agenten kun skal kende sidens adresse."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import os
import secrets
import socket
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from app.auth import get_current_user

router = APIRouter()
STORE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "pictures"
ROOM = 200 * 1024 * 1024
MAX_PAGE, MAX_IMAGE = 3 * 1024 * 1024, 10 * 1024 * 1024
KINDS = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"GIF8": "image/gif"}
_failed: dict[str, float] = {}
_jobs: dict[str, asyncio.Task[bool]] = {}
_few = asyncio.Semaphore(6)


class Nothing(Exception):
    pass


_BLOCKED_V4_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT / Tailscale
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("198.18.0.0/15"),
)
_BLOCKED_V6_NETS = (
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b::/96"),    # NAT64 well-known
    ipaddress.ip_network("64:ff9b:1::/48"),  # NAT64 local-use
    ipaddress.ip_network("2002::/16"),       # 6to4
    ipaddress.ip_network("fc00::/7"),        # ULA
    ipaddress.ip_network("fe80::/10"),       # link-local
)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")


def is_public_ip(ip_str: str) -> bool:
    """True kun for reelle globale offentlige IP-adresser (pakker IPv4-mapped IPv6 ud og afviser CGNAT/NAT64)."""
    raw = str(ip_str).strip()
    if not raw or "%" in raw:
        return False
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr.teredo is not None or addr.sixtofour is not None:
            return False
        elif any(addr in net for net in _BLOCKED_V6_NETS):
            return False
    if isinstance(addr, ipaddress.IPv4Address) and any(addr in net for net in _BLOCKED_V4_NETS):
        return False
    return bool(
        addr.is_global
        and not (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_reserved
            or addr.is_multicast
            or addr.is_unspecified
        )
    )


def safe_public_url(url: str) -> bool:
    """Validerer at en URL har http/https, ingen userinfo, standardport og ikke peger på lokal/privat vært."""
    try:
        at = urlsplit(str(url).strip())
        port = at.port
    except ValueError:
        return False
    if at.scheme not in ("http", "https") or not at.hostname or at.username or at.password or port not in (None, 80, 443):
        return False
    host = at.hostname.strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return "." in host
    return is_public_ip(host)


async def _address(host: str, port: int) -> str:
    """Kun rigtige adresser på internettet: et svar må ikke kunne få hubben til at kigge rundt i huset."""
    found = {x[4][0] for x in await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    if not found or not all(is_public_ip(ip) for ip in found):
        raise Nothing("adressen er ikke på internettet")
    normalized = []
    for ip in found:
        addr = ipaddress.ip_address(ip)
        normalized.append(str(addr.ipv4_mapped) if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None else str(addr))
    return sorted(normalized, key=lambda ip: ":" in ip)[0]


async def _get(client: httpx.AsyncClient, url: str) -> tuple[str, str, bytes]:
    """Den endelige adresse, typen og indholdet."""
    for _ in range(5):
        if not safe_public_url(url):
            raise Nothing("adressen kan ikke bruges")
        at = urlsplit(url)
        ip = await _address(at.hostname or "", at.port or (443 if at.scheme == "https" else 80))
        # Der forbindes til netop den adresse, der blev godkendt.
        to = httpx.URL(url).copy_with(host=ip, fragment=None)
        headers = {"Host": at.netloc, "User-Agent": "Mozilla/5.0 (compatible; AI-CLI-Hub)", "Accept": "text/html,image/avif,image/webp,image/*;q=0.9,*/*;q=0.5", "Accept-Language": "da,en;q=0.7"}
        async with client.stream("GET", to, headers=headers, extensions={"sni_hostname": at.hostname}) as resp:
            if resp.is_redirect:
                url = urljoin(url, resp.headers.get("location", ""))
                continue
            if resp.status_code != 200:
                raise Nothing(f"HTTP {resp.status_code}")
            kind, got = resp.headers.get("content-type", "").split(";")[0].strip().lower(), bytearray()
            image = kind.startswith("image/")
            async for part in resp.aiter_bytes():
                got += part
                image = image or bool(kind_of(bytes(got[:16])))  # nogle sider siger ikke, at det er et billede
                most = MAX_IMAGE if image else MAX_PAGE
                if len(got) > most:
                    if image:
                        raise Nothing("billedet er for stort")
                    break
            return url, kind, bytes(got[:MAX_IMAGE if image else MAX_PAGE])
    raise Nothing("for mange omveje")


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: dict[str, str] = {}
        self.data: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        name = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
        if tag == "meta" and name in ("og:image", "og:image:secure_url", "og:image:url", "twitter:image", "twitter:image:src", "image"):
            self.found.setdefault("meta", a.get("content", ""))
        elif tag == "link" and a.get("rel", "").lower() == "image_src":
            self.found.setdefault("link", a.get("href", ""))
        elif tag == "img" and name == "image":
            self.found.setdefault("img", a.get("src", ""))
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self.data = ""

    def handle_data(self, data: str) -> None:
        if self.data is not None:
            self.data += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self.data is not None:
            try:
                if image := _product(json.loads(self.data)):
                    self.found.setdefault("product", image)
            except (ValueError, RecursionError):
                pass
            self.data = None


def _product(node: Any) -> str:
    """Varens eget billede, når siden er en vare."""
    if isinstance(node, list):
        return next((x for x in map(_product, node) if x), "")
    if not isinstance(node, dict):
        return ""
    kinds = node.get("@type")
    if "Product" in (kinds if isinstance(kinds, list) else [kinds]):
        image = node.get("image")
        while isinstance(image, list) and image:
            image = image[0]
        if isinstance(image, dict):
            image = image.get("url") or image.get("contentUrl")
        if isinstance(image, str) and image:
            return image
    return _product(node.get("@graph")) or _product(node.get("mainEntity"))


def picture_in(page: str) -> str:
    seen = _Page()
    seen.feed(page)
    return next((seen.found[k].strip() for k in ("product", "meta", "link", "img") if seen.found.get(k, "").strip()), "")


def kind_of(data: bytes) -> str:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    return next((k for start, k in KINDS.items() if data.startswith(start)), "")


def _keep(file: Path, data: bytes) -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    part = file.with_suffix(f".{secrets.token_hex(4)}.ny")
    part.write_bytes(data)
    part.replace(file)
    files = []
    for f in STORE.glob("*.pic"):
        with contextlib.suppress(FileNotFoundError):  # et andet billede ryddede op imens
            files.append((f.stat().st_mtime, f.stat().st_size, f))
    used = 0
    for _, size, old in sorted(files, reverse=True):
        used += size
        if used > ROOM:
            old.unlink(missing_ok=True)


async def _find(url: str, file: Path) -> bool:
    try:
        async with _few, asyncio.timeout(20), httpx.AsyncClient(timeout=httpx.Timeout(10, connect=5), trust_env=False) as client:
            at, kind, data = await _get(client, url)
            if not kind_of(data):
                if "html" not in kind:
                    raise Nothing("hverken side eller billede")
                image = picture_in(data.decode("utf-8", errors="replace"))
                if not image:
                    raise Nothing("siden har intet billede")
                _, _, data = await _get(client, urljoin(at, image))
            if not kind_of(data):
                raise Nothing("ikke et billede")
            await asyncio.to_thread(_keep, file, data)
            return True
    except (Nothing, httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, TimeoutError):
        if len(_failed) > 500:
            _failed.clear()
        _failed[url] = time.monotonic()
        return False


@router.get("/api/picture")
async def api_picture(url: str = Query(min_length=8, max_length=1500), _user: str = Depends(get_current_user)):
    file = STORE / f"{hashlib.sha256(url.encode()).hexdigest()}.pic"
    if not file.is_file():
        if time.monotonic() - _failed.get(url, -9e9) < 900:
            raise HTTPException(status_code=404, detail="Siden har intet billede", headers={"Cache-Control": "private, max-age=300"})
        job = _jobs.get(url)
        if job is None:
            job = _jobs[url] = asyncio.create_task(_find(url, file))
            job.add_done_callback(lambda _: _jobs.pop(url, None))
        if not await asyncio.shield(job):
            raise HTTPException(status_code=404, detail="Siden har intet billede", headers={"Cache-Control": "private, max-age=300"})
    with file.open("rb") as f:
        kind = kind_of(f.read(16))
    return FileResponse(file, media_type=kind or "application/octet-stream", headers={"Cache-Control": "private, max-age=604800", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})
