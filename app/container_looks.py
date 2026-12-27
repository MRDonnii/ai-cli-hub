"""Ikoner og korte beskrivelser til containerne på siden Maskiner.

Det, brugeren selv vælger, står i DATA_DIR/container-looks.json: {"<maskine>": {"<container>": {"text": "...", "icon": "<fil>"}}}
og billederne i DATA_DIR/container-icons. Kendte programmer får ellers et ikon og en tekst ud fra navnet på deres image.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from app import machines_manager as mm

LOOKS_FILE = mm.DATA_DIR / "container-looks.json"
ICONS_DIR = mm.DATA_DIR / "container-icons"
_CDN = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/"
_MAX = 1_000_000
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,60}\Z")
_FILE = re.compile(r"[a-z0-9][a-z0-9-]{0,80}\.(png|jpg|webp)\Z")
_missing: dict[str, float] = {}
_lock = threading.Lock()

# Sidste led i image-navnet: (ikon, tekst). Det første ord, der passer, vinder.
KNOWN: list[tuple[str, str, str]] = [
    ("ai-cli-hub", "", "AI-hubben, du bruger lige nu."),
    ("immich", "immich", "Billeder og videoer med backup fra telefonen."),
    ("music-assistant", "music-assistant", "Styrer musikken og sender den til højttalerne."),
    ("home-assistant", "home-assistant", "Styrer dit smarte hjem."),
    ("homeassistant", "home-assistant", "Styrer dit smarte hjem."),
    ("esphome", "esphome", "Bygger og opdaterer software til ESP-enheder."),
    ("zigbee2mqtt", "zigbee2mqtt", "Forbinder Zigbee-enheder med dit smarte hjem."),
    ("mosquitto", "mosquitto", "Sender beskeder mellem smart home-enheder (MQTT)."),
    ("homebridge", "homebridge", "Viser andre enheder i Apple Hjem."),
    ("scrypted", "scrypted", "Forbinder kameraer med dit smarte hjem."),
    ("go2rtc", "go2rtc", "Sender kamerabilleder hurtigt videre."),
    ("frigate", "frigate", "Optager fra kameraer og genkender personer og biler."),
    ("adguardhome", "adguard-home", "Blokerer reklamer og sporing på netværket."),
    ("pihole", "pi-hole", "Blokerer reklamer og sporing på netværket."),
    ("cloudflared", "cloudflared", "Giver adgang udefra uden åbne porte."),
    ("tailscale", "tailscale", "Privat netværk mellem dine enheder."),
    ("nginx-proxy-manager", "nginx-proxy-manager", "Sender adresser videre til de rigtige tjenester."),
    ("nginx", "nginx", "Viser hjemmesider."),
    ("caddy", "caddy", "Sender adresser videre til de rigtige tjenester."),
    ("traefik", "traefik", "Sender adresser videre til de rigtige tjenester."),
    ("swag", "nginx", "Sender adresser videre til de rigtige tjenester."),
    ("vaultwarden", "vaultwarden", "Gemmer dine adgangskoder."),
    ("nextcloud", "nextcloud", "Dine egne filer i skyen."),
    ("paperless-ngx", "paperless-ngx", "Arkiv til papirer og dokumenter."),
    ("mariadb", "mariadb", "Database, som andre programmer gemmer i."),
    ("mysql", "mysql", "Database, som andre programmer gemmer i."),
    ("postgres", "postgresql", "Database, som andre programmer gemmer i."),
    ("influxdb", "influxdb", "Database til målinger over tid."),
    ("grafana", "grafana", "Viser målinger som grafer."),
    ("redis", "redis", "Husker midlertidige data for andre programmer."),
    ("valkey", "valkey", "Husker midlertidige data for andre programmer."),
    ("pms-docker", "plex", "Afspiller film og serier."),
    ("plex", "plex", "Afspiller film og serier."),
    ("jellyfin", "jellyfin", "Afspiller film og serier."),
    ("emby", "emby", "Afspiller film og serier."),
    ("sonarr", "sonarr", "Holder styr på serier."),
    ("radarr", "radarr", "Holder styr på film."),
    ("prowlarr", "prowlarr", "Søger for Sonarr og Radarr."),
    ("bazarr", "bazarr", "Finder undertekster."),
    ("qbittorrent", "qbittorrent", "Henter filer."),
    ("sabnzbd", "sabnzbd", "Henter filer."),
    ("open-webui", "open-webui", "Chat med lokale AI-modeller."),
    ("ollama", "ollama", "Kører AI-modeller lokalt."),
    ("uptime-kuma", "uptime-kuma", "Holder øje med, om tjenester svarer."),
    ("glances", "glances", "Viser, hvor meget serveren arbejder."),
    ("netdata", "netdata", "Viser, hvor meget serveren arbejder."),
    ("portainer", "portainer", "Styrer containere."),
    ("watchtower", "watchtower", "Opdaterer containere."),
    ("fenrus", "fenrus", "Startside med genveje."),
    ("homarr", "homarr", "Startside med genveje."),
    ("homepage", "homepage", "Startside med genveje."),
]


def known(image: str, name: str = "") -> tuple[str, str]:
    """(ikon, tekst) for et kendt program. Hele ord skal passe, så `redis-exporter-x` ikke rammer ved et tilfælde midt i et ord."""
    last = image.split("@")[0].rsplit("/", 1)[-1].split(":")[0].lower()
    if name.startswith("aihub-vm-"):
        return ("windows-11", "Testmaskine med Windows.") if last == "windows" else ("linux", "Testmaskine med Linux.")
    for word, slug, text in KNOWN:
        if re.search(rf"(?:^|[-_.]){re.escape(word)}(?:$|[-_.])", last):
            return slug, text
    return "", ""


def _looks() -> dict[str, Any]:
    try:
        data = json.loads(LOOKS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _own(mid: str, name: str) -> dict[str, Any]:
    mine = _looks().get(mid)
    look = mine.get(name) if isinstance(mine, dict) else None
    return look if isinstance(look, dict) else {}


def dress(mid: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sætter `text`, `icon` og `own` på hver container. `icon` skifter, når billedet gør, så browseren ikke viser det gamle."""
    mine = _looks().get(mid)
    mine = mine if isinstance(mine, dict) else {}
    out = []
    for c in items:
        look = mine.get(c["name"])
        look = look if isinstance(look, dict) else {}
        slug, text = known(c.get("image", ""), c["name"])
        icon = str(look.get("icon") or "") or slug
        out.append({**c, "text": str(look.get("text") or "") or text, "icon": icon, "own_text": str(look.get("text") or ""), "own_icon": bool(look.get("icon"))})
    return out


def _kind(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def save(mid: str, name: str, text: str | None, icon: str | None) -> None:
    """None: uændret. Tom tekst: tilbage til hubbens eget forslag. `icon` er et billede som base64."""
    mm._get(mid)
    name = mm._container_name(name)
    file, data = "", b""
    if icon:
        try:
            data = base64.b64decode(icon.split(",", 1)[-1], validate=True)
        except ValueError:
            raise ValueError("Billedet kunne ikke læses")
        kind = _kind(data)
        if not kind:
            raise ValueError("Brug et billede af typen PNG, JPG eller WebP")
        if len(data) > _MAX:
            raise ValueError("Billedet er for stort")
        file = f"own-{hashlib.sha256(f'{mid}/{name}/'.encode() + data).hexdigest()[:32]}.{kind}"
        _write(ICONS_DIR / file, data)
    with mm.edit_json(LOOKS_FILE, {}) as looks:
        look = looks.setdefault(mid, {}).setdefault(name, {})
        old = str(look.get("icon") or "")
        if text is not None:
            look["text"] = " ".join(text.split())[:200]
        if icon is not None:
            look["icon"] = file
        for key in [k for k, v in look.items() if not v]:
            del look[key]
        if not look:
            del looks[mid][name]
        if not looks[mid]:
            del looks[mid]
    if icon is not None and old != file and _FILE.match(old):
        (ICONS_DIR / old).unlink(missing_ok=True)


def forget_machine(mid: str) -> None:
    if mid not in _looks():
        return
    with mm.edit_json(LOOKS_FILE, {}) as looks:
        gone = looks.pop(mid, None) or {}
    for look in gone.values():
        if isinstance(look, dict) and _FILE.match(str(look.get("icon") or "")):
            (ICONS_DIR / look["icon"]).unlink(missing_ok=True)


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def picture(icon: str) -> Path | None:
    """Filen til et ikon fra listen. Et kendt programs ikon hentes én gang og gemmes. Kun ikonets navn sendes ud af huset."""
    if _FILE.match(icon) and icon.startswith("own-"):
        path = ICONS_DIR / icon
        return path if path.is_file() else None
    if not _SLUG.match(icon) or icon not in _SLUGS:
        return None
    path = ICONS_DIR / f"std-{icon}.png"
    if path.is_file():
        return path
    with _lock:
        if path.is_file():
            return path
        if time.monotonic() < _missing.get(icon, 0):
            return None
        try:
            res = httpx.get(f"{_CDN}{icon}.png", timeout=6, follow_redirects=True, headers={"User-Agent": "AI-CLI-Hub"})
            if res.status_code == 200 and _kind(res.content) == "png" and len(res.content) <= _MAX:
                _write(path, res.content)
                return path
            _missing[icon] = time.monotonic() + 86400
        except (httpx.HTTPError, OSError):
            for slug in _SLUGS:  # intet net: prøv ikke hvert ikon for sig, for så står siden og venter
                _missing[slug] = time.monotonic() + 600
    return None


_SLUGS = {slug for _, slug, _ in KNOWN if slug} | {"windows-11", "linux"}
