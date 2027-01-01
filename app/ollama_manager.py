"""Ollama: egne modeller på egen maskine.

Chat går direkte til Ollama med hubbens egen historik. Som agent kører modellen gennem Codex, så den kan
læse filer og bruge kommandoer ligesom de andre agenter. Intet af det går uden for huset.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import struct
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import account_names, filer, plain_text
from app.auth import get_current_user
from app.chat_mode import inline_files, own_files, system_prompt
from app.ollama_chat import OllamaError, call as _call

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
CONFIG_FILE = DATA_DIR / "ollama.json"
CODEX_HOME = HOME / ".codex-ollama"
DEFAULT_CONTEXT = 16384
CONTEXTS = (8192, 16384, 32768, 65536)
_ALIAS = "-aihub"  # samme model med plads til en længere samtale, når den arbejder som agent
_CODEX_OFF = ("multi_agent", "apps", "plugins", "hooks", "memories", "browser_use", "computer_use", "image_generation")
_IMAGE_RE = re.compile(r"\.(png|jpe?g|webp|gif)$", re.I)
_LOCK = threading.RLock()


# ---------- Adresse og valg ----------

def config() -> dict[str, Any]:
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    preset = os.environ.get("AI_HUB_OLLAMA_URL", "").strip()
    try:
        return {"url": clean_url(preset)} if preset else {}
    except OllamaError:
        return {}


def _save(data: dict[str, Any]) -> None:
    filer.write(CONFIG_FILE, data)


def _change(**values: Any) -> dict[str, Any]:
    with _LOCK:
        data = {**config(), **values}
        _save(data)
        return data


def is_paused() -> bool:
    return bool(config().get("paused"))


def set_paused(paused: bool) -> bool:
    _change(paused=bool(paused))
    return bool(paused)


def connected() -> bool:
    cfg = config()
    return bool(cfg.get("url")) and not bool(cfg.get("paused"))


def context_size() -> int:
    value = config().get("context")
    return value if value in CONTEXTS else DEFAULT_CONTEXT


def clean_url(raw: str) -> str:
    """Tager imod "192.0.2.10", "192.0.2.10:11434" og en hel adresse, også med /v1 eller /api bagpå."""
    text = raw.strip().rstrip("/")
    if not re.match(r"^https?://", text, re.I):
        if "://" in text:
            raise OllamaError("Adressen skal begynde med http:// eller https://")
        text = f"http://{text}"
    try:
        parts = urlsplit(text)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        raise OllamaError("Adressen kan ikke læses. Skriv for eksempel 192.168.1.10:11434") from None
    if not re.fullmatch(r"[A-Za-z0-9._:-]+", host) or parts.username or parts.password:
        raise OllamaError("Adressen kan ikke læses. Skriv for eksempel 192.168.1.10:11434")
    if port is None and parts.scheme.lower() == "http":
        port = 11434
    path = re.sub(r"/(v1|api)$", "", parts.path.rstrip("/"))
    if not re.fullmatch(r"[A-Za-z0-9._~/-]*", path):
        raise OllamaError("Adressen kan ikke læses. Skriv for eksempel 192.168.1.10:11434")
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme.lower()}://{shown}{f':{port}' if port else ''}{path}"


# ---------- Modeller ----------

def _fetch_models(url: str) -> list[dict[str, Any]]:
    """Modellerne på maskinen med det, de kan. Kun dem, der kan skrive tekst."""
    data = _call(url, "/api/tags")
    if not isinstance(data.get("models"), list):
        raise OllamaError(f"Der svarer noget på {url}, men det er ikke Ollama.")
    raw = [m for m in data["models"] if isinstance(m, dict) and m.get("name") and not str(m["name"]).removesuffix(":latest").endswith(_ALIAS)]

    def describe(m: dict[str, Any]) -> dict[str, Any] | None:
        name = str(m["name"])
        details = m.get("details") or {}
        caps, limit = m.get("capabilities"), details.get("context_length")
        if caps is None or not limit:  # ældre Ollama oplyser det kun for én model ad gangen
            try:
                shown = _call(url, "/api/show", {"model": name})
            except OllamaError:
                shown = {}
            caps = caps if caps is not None else shown.get("capabilities")
            limit = limit or next((v for k, v in (shown.get("model_info") or {}).items() if k.endswith(".context_length")), 0)
        caps = caps if caps is not None else ["completion"]
        if "completion" not in caps:
            return None
        return {
            "name": name,
            "size": int(m.get("size") or 0),
            "params": str(details.get("parameter_size") or ""),
            "family": str(details.get("family") or ""),
            "limit": int(limit or 0),
            "vision": "vision" in caps,
            "tools": "tools" in caps,
            "thinking": "thinking" in caps,
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        return sorted((m for m in pool.map(describe, raw) if m), key=lambda m: m["name"].lower())


def _gateway() -> str:
    """Værtsmaskinen set inde fra containeren."""
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            cols = line.split()
            if cols[1] == "00000000" and int(cols[3], 16) & 2:
                return socket.inet_ntoa(struct.pack("<L", int(cols[2], 16)))
    except (OSError, ValueError, IndexError):
        pass
    return ""


def find_nearby() -> list[str]:
    """Adresser, hvor der svarer en Ollama: samme maskine, værten eller en container ved siden af."""
    hosts = ["127.0.0.1", "host.docker.internal", "ollama", _gateway()]

    def probe(host: str) -> str:
        url = f"http://{host}:11434"
        try:
            return url if _call(url, "/api/version", timeout=1.5).get("version") else ""
        except OllamaError:
            return ""

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [u for u in pool.map(probe, [h for h in dict.fromkeys(hosts) if h]) if u]


# ---------- Til modelvalget ----------

def refresh_models() -> list[dict[str, Any]]:
    """Henter listen igen. Er maskinen slukket, beholdes den sidst kendte liste."""
    url = config().get("url")
    if not url:
        return []
    try:
        models = _fetch_models(url)
    except OllamaError:
        return config().get("models") or []
    with _LOCK:
        if config().get("url") == url:
            _change(models=models)
    return models


def known_models() -> list[dict[str, Any]]:
    return (config().get("models") or []) if connected() else []


def _efforts(m: dict[str, Any]) -> list[str]:
    if not m.get("thinking"):
        return []
    return ["low", "medium", "high"] if m.get("family") == "gptoss" else ["low", "high"]


def catalog_entry() -> dict[str, Any] | None:
    if not connected():
        return None
    models = known_models()
    ids = [m["name"] for m in models]
    # Forslag: helst en, der både kan arbejde som agent og se billeder. Den største af dem først.
    best = max(models, key=lambda m: (m["tools"], m["thinking"], m["vision"], m["size"]), default=None)
    return {
        "id": "ollama",
        "name": account_names.full("Ollama", "ollama"),
        "vendor": "Egen maskine",
        "color": "#e5e7eb",
        "default_model": best["name"] if best else "",
        "efforts": [],
        "default_effort": "",
        "models": [
            {
                "id": m["name"],
                "label": m["name"].removesuffix(":latest"),
                "efforts": _efforts(m),
                "default_effort": "low" if _efforts(m) else "",
            }
            for m in models
        ],
        "chat_name": account_names.full("Ollama", "ollama"),
        "chat_models": ids,
        "agent_models": [m["name"] for m in models if m["tools"]],
    }


def model_info(name: str) -> dict[str, Any] | None:
    return next((m for m in known_models() if m["name"] == name), None)


def _context_for(name: str) -> int:
    limit = (model_info(name) or {}).get("limit") or 0
    return min(context_size(), limit) if limit else context_size()


# ---------- Agent ----------

def codex_home_for(model: str = "") -> Path:
    """Model-specifik CODEX_HOME, så parallelle Ollama-agenter med forskellige modeller ikke overskriver hinandens config.toml."""
    if not model:
        return CODEX_HOME
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", model).strip("-.")[:60]
    return HOME / f".codex-ollama-{slug}-{hashlib.sha256(model.encode()).hexdigest()[:6]}"  # to navne kan ellers blive til det samme


def prepare_agent(model: str) -> str:
    """Laver udgaven af modellen med lang hukommelse. Den deler filer med originalen og fylder ikke noget."""
    url = config().get("url")
    if not url:
        raise OllamaError("Ollama er ikke koblet på. Det gøres under Konti og login.")
    info = model_info(model)
    if info and not info["tools"]:
        raise OllamaError(f"{model} kan ikke arbejde som agent, for den kan ikke bruge værktøjer. Skift til Chat, eller vælg en anden model.")
    alias, size = f"{model}{_ALIAS}", _context_for(model)
    home = codex_home_for(model)
    with _LOCK:
        aliases = config().get("aliases") or []
        # Kun det, hubben selv laver, må fjernes igen. Flere hubber kan bruge samme Ollama.
        ours = alias in aliases or not any(isinstance(m, dict) and m.get("name") == alias for m in _call(url, "/api/tags").get("models") or [])
        _call(url, "/api/create", {"model": alias, "from": model, "parameters": {"num_ctx": size}, "stream": False}, timeout=60)
        if ours and alias not in aliases:
            _change(aliases=[*aliases, alias])
        home.mkdir(parents=True, exist_ok=True)
        # Samtalerne ligger samlet, så de kan fortsætte, også når der skiftes model, og hubben kan finde dem ét sted.
        kept, link = CODEX_HOME / "sessions", home / "sessions"
        kept.mkdir(parents=True, exist_ok=True)
        if not link.exists():
            link.unlink(missing_ok=True)
            link.symlink_to(kept)
        tmp = home / "config.toml.ny"  # skiftes på én gang, så en agent, der starter imens, ikke læser en halv fil
        try:
            tmp.write_text(
                "# Skrives af AI CLI Hub, når en Ollama-model arbejder som agent.\n"
                'model_provider = "hub_ollama"\n'
                f"model_context_window = {size}\n"
                f"model_auto_compact_token_limit = {int(size * 0.75)}\n"
                f"project_doc_max_bytes = {size // 4}\n"
                'web_search = "disabled"\n'
                "[model_providers.hub_ollama]\n"
                'name = "Ollama"\n'
                f"base_url = {json.dumps(url + '/v1')}\n"
                'wire_api = "responses"\n',
                encoding="utf-8",
            )
            tmp.replace(home / "config.toml")
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    return alias


def agent_flags(alias: str) -> list[str]:
    flags = ["-m", alias]
    for feature in _CODEX_OFF:
        flags += ["--disable", feature]
    return flags


# ---------- Chat ----------

def chat_command() -> list[str]:
    return [sys.executable, "-P", "-m", "app.ollama_chat"]


def chat_request(chat: dict[str, Any], prompt: str, model: str, effort: str, attachments: list[dict[str, Any]], folder: Path) -> bytes:
    """Alt, hvad modellen skal have med: tidligere beskeder, den nye besked og filer fra samtalens egen mappe."""
    info = model_info(model) or {}
    size = _context_for(model)
    system = system_prompt("ollama")
    attachments = own_files(folder, attachments)
    if not info.get("vision") and any(_IMAGE_RE.search(a["path"]) for a in attachments):
        other = next((m["name"] for m in known_models() if m["vision"]), "")
        raise OllamaError(f"{model} kan ikke se billeder." + (f" Det kan {other}." if other else ""))
    files = inline_files(attachments)
    if files:
        prompt = f"{files}\n\n{prompt}"
    room = most = int(size * 0.7) * 3  # tegn; resten er til svaret
    if len(prompt) + len(system) > room:
        raise OllamaError(f"Beskeden er for lang til modellen. Der er plads til omkring {room // 1000}.000 tegn. Vælg en længere hukommelse under Konti og login.")
    room -= len(prompt) + len(system)

    def images(items: list[dict[str, Any]]) -> list[str]:
        return [a["path"] for a in own_files(folder, items) if _IMAGE_RE.search(a["path"])] if info.get("vision") else []

    past: list[dict[str, Any]] = []
    pictures = 2
    msgs = list(chat.get("messages") or [])
    compact = chat.get("compact") if isinstance(chat.get("compact"), dict) else None
    if compact:
        msgs = plain_text.since(compact, msgs)
        summary = str(compact.get("summary") or "").strip()
        if summary:
            note = f"\n\n[OPSUMMERING AF TIDLIGERE SAMTALE — fortsæt herfra]\n{summary}"
            system += note
            room -= len(note)
    for m in reversed(msgs):
        if m.get("compact_noop"):
            continue
        text = plain_text.said(m)
        if m.get("role") not in ("user", "assistant") or not text or text.startswith("⚠️"):
            continue
        room -= len(text)
        if room < 0:
            break
        item: dict[str, Any] = {"role": m["role"], "content": text}
        found = images(m.get("attachments") or [])[:pictures] if m["role"] == "user" else []
        if found:
            item["image_paths"] = found
            pictures -= len(found)
        past.append(item)
    past.reverse()
    while past and past[0]["role"] != "user":
        past.pop(0)
    return json.dumps({
        "url": config().get("url"),
        "model": model,
        "think": None if not info.get("thinking") else (effort or "low") if info.get("family") == "gptoss" else effort not in ("", "low"),
        "context": size,
        "filled": 100 - max(0, room) * 100 // most,  # når det når 100, falder de ældste beskeder ud
        "messages": [{"role": "system", "content": system}, *past, {"role": "user", "content": prompt, "image_paths": images(attachments)}],
    }).encode()


# ---------- Siden ----------

router = APIRouter(prefix="/api/ollama")


class ConnectReq(BaseModel):
    url: str


class SettingsReq(BaseModel):
    context: int


def _status() -> dict[str, Any]:
    conf = config()
    out: dict[str, Any] = {"url": conf.get("url") or "", "connected": bool(conf.get("url")), "context": context_size(), "contexts": CONTEXTS, "models": [], "error": "", "version": ""}
    if not out["connected"]:
        out["found"] = find_nearby()
        return out
    try:
        out["version"] = str(_call(conf["url"], "/api/version", timeout=4).get("version") or "")
        out["models"] = refresh_models()
    except OllamaError as exc:
        out["error"] = str(exc)
        out["models"] = known_models()
    return out


def _forget_catalog() -> None:
    from app import chat_manager

    chat_manager.rebuild_catalog()


@router.get("/status")
def api_status(_user: str = Depends(get_current_user)) -> dict[str, Any]:
    before = known_models()
    status = _status()
    if known_models() != before:
        _forget_catalog()  # så nye modeller også kan vælges i samtalerne
    return status


@router.post("/connect")
def api_connect(req: ConnectReq, _user: str = Depends(get_current_user)) -> dict[str, Any]:
    try:
        url = clean_url(req.url)
        models = _fetch_models(url)
    except OllamaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    _remove_aliases()
    _change(url=url, models=models, aliases=[])
    _forget_catalog()
    return _status()


@router.post("/settings")
def api_settings(req: SettingsReq, _user: str = Depends(get_current_user)) -> dict[str, Any]:
    if req.context not in CONTEXTS:
        raise HTTPException(status_code=400, detail="Vælg en af længderne på listen.")
    _change(context=req.context)
    return _status()


@router.post("/disconnect")
def api_disconnect(_user: str = Depends(get_current_user)) -> dict[str, Any]:
    disconnect()
    return _status()


def disconnect() -> None:
    _remove_aliases()
    with _LOCK:
        _save({"url": "", "context": context_size()})  # tom adresse, så AI_HUB_OLLAMA_URL ikke kobler den på igen
    account_names.rename("ollama", "")
    _forget_catalog()


def _remove_aliases() -> None:
    """Fjerner de udgaver af modellerne, hubben selv har lavet i Ollama."""
    with _LOCK:
        conf = dict(config())
        url = conf.get("url")
        if not url:
            return
        for alias in list(conf.get("aliases") or []):
            if not str(alias).endswith(_ALIAS):
                continue
            try:
                _call(url, "/api/delete", {"model": alias}, timeout=10, method="DELETE")
            except (OllamaError, KeyError, OSError):
                continue
