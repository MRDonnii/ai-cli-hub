"""Unraid-servere med en API-nøgle i stedet for SSH. Nøglen ligger i hubben (machine-secrets) og vises aldrig igen."""
from __future__ import annotations

import ipaddress
import json
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

ACTIONS = {"start": "start", "stop": "stop", "restart": "restart"}
DONE = {"start": "startet", "stop": "stoppet", "restart": "genstartet"}
SETTLE_S = 15


def clean_url(raw: str) -> str:
    """Adressen på Unraid uden sti. http er kun tilladt på det lokale net, for ellers kan nøglen læses undervejs."""
    text = str(raw or "").strip()
    if "://" not in text:
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            pass
        else:
            if ip.version == 6:
                text = f"[{text}]"
        try:
            guess = urlsplit("//" + text).hostname or ""
        except ValueError:
            guess = ""
        text = ("http://" if guess and _private(guess) else "https://") + text
    try:
        parts = urlsplit(text)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        host, port = "", None
    if not host or parts.scheme not in ("http", "https") or parts.username or any(c in host for c in " \\%"):
        raise ValueError("Skriv adressen på din Unraid, f.eks. https://unraid.eksempel.dk eller 192.168.1.50")
    if parts.scheme == "http" and not _private(host):
        raise ValueError("Adressen skal begynde med https://, når serveren ikke er på dit eget net. Ellers kan nøglen læses undervejs.")
    return f"{parts.scheme}://{f'[{host}]' if ':' in host else host}{f':{port}' if port else ''}".lower()


def _private(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        return ip.is_private or ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return host.lower().endswith((".local", ".lan", ".home", ".internal")) or "." not in host


def ask(url: str, key: str, query: str, variables: dict[str, Any] | None = None, timeout: float = 20, whole: bool = False) -> dict[str, Any]:
    """whole: svaret skal være helt uden fejl. Ellers bruges den del, der kom med."""
    from app.machines_manager import MachineError

    try:
        # Ingen viderestilling: nøglen må ikke sendes til en anden adresse end den, brugeren har skrevet.
        res = httpx.post(f"{url}/graphql", json={"query": query, "variables": variables or {}}, timeout=timeout, follow_redirects=False,
                         headers={"x-api-key": key, "Origin": url, "User-Agent": "AI-CLI-Hub"})
    except httpx.ConnectError as exc:
        if "certificate" in str(exc).lower():
            raise MachineError("offline", "Serverens certifikat kan ikke godkendes. Brug den adresse, Unraid selv viser, eller http:// på dit eget net.")
        raise MachineError("offline", "Unraid svarer ikke på adressen")
    except httpx.HTTPError:
        raise MachineError("offline", "Unraid svarede ikke i tide")
    if res.is_redirect:
        raise MachineError("offline", f"Unraid sender videre til {clean_host(res.headers.get('location', ''))}. Brug den adresse i stedet.")
    try:
        data = res.json()
    except ValueError:
        data = None
    not_unraid = MachineError("offline", f"Der svarer noget på adressen, men det er ikke Unraids API (svar {res.status_code}). Det kræver Unraid 7.2 eller nyere.")
    if not isinstance(data, dict):
        raise not_unraid
    errors = data.get("errors") or []
    if errors:
        first = errors[0] if isinstance(errors[0], dict) else {}
        code = str((first.get("extensions") or {}).get("code") or "")
        text = str(first.get("message") or "ukendt fejl")[:300]
        if code == "UNAUTHENTICATED" or res.status_code == 401:
            raise MachineError("auth", "Unraid kender ikke nøglen")
        if code == "FORBIDDEN" or "forbidden" in text.lower():
            raise MachineError("denied", "Nøglen har ikke lov til det. Giv den flere rettigheder i Unraid.")
        if whole or not data.get("data") or not any(data["data"].values()):
            raise RuntimeError(f"Unraid svarede: {text}")
    elif res.status_code in (401, 403):  # f.eks. en server foran Unraid, der selv siger nej
        raise MachineError("auth", f"Adressen afviste nøglen (svar {res.status_code})")
    if res.status_code >= 400 and not errors or not isinstance(data.get("data"), dict):
        raise not_unraid
    return data["data"]


def clean_host(location: str) -> str:
    try:
        parts = urlsplit(location)
        return f"{parts.scheme}://{parts.netloc}" if parts.netloc else "en anden adresse"
    except ValueError:
        return "en anden adresse"


def query(machine: dict[str, Any], text: str, variables: dict[str, Any] | None = None, timeout: float = 20, whole: bool = False) -> dict[str, Any]:
    from app.machines_manager import SECRETS_DIR, MachineError

    try:
        key = (SECRETS_DIR / machine["id"]).read_text(encoding="utf-8").strip()
    except OSError:
        raise MachineError("auth", "Nøglen mangler i hubben. Skriv den igen.")
    return ask(machine["url"], key, text, variables, timeout, whole)


def detect(url: str, key: str) -> str:
    """Prøver nøglen og svarer med serverens navn."""
    from app.machines_manager import MachineError

    info = ask(url, key, "{ info { os { hostname } } docker { containers { id } } }").get("info")
    if not isinstance(info, dict) or not isinstance(info.get("os"), dict):
        raise MachineError("offline", "Adressen svarer, men fortæller ikke, hvilken Unraid det er. Er det den rigtige adresse?")
    return str(info["os"].get("hostname") or "")


def probe(machine: dict[str, Any]) -> dict[str, Any]:
    data = query(machine, "{ info { os { uptime } } metrics { cpu { percentTotal } memory { total available } } }", timeout=12)
    out: dict[str, Any] = {}
    metrics = data.get("metrics") or {}
    mem = metrics.get("memory") or {}
    if mem.get("total"):
        out["mem"] = f"{(mem['total'] - mem.get('available', 0)) / 2**30:.1f} / {mem['total'] / 2**30:.1f} GB"
    if (metrics.get("cpu") or {}).get("percentTotal") is not None:
        out["load"] = f"{metrics['cpu']['percentTotal']:.0f} %"
    booted = str(((data.get("info") or {}).get("os") or {}).get("uptime") or "")
    try:
        out["uptime_hours"] = max(0, round((time.time() - datetime.fromisoformat(booted.replace("Z", "+00:00")).timestamp()) / 3600))
    except ValueError:
        pass
    return out


# --- Containere og virtuelle maskiner ---

def _is_hub(cid: str, name: str) -> bool:
    """Er det containeren, hubben selv kører i? Unraid skriver serverens id foran containerens: <server>:<container>."""
    from app.machines_manager import SELF_CONTAINER, _own_container_id

    own, cid = _own_container_id(), cid.rsplit(":", 1)[-1]
    # Begge kan være den korte udgave på 12 tegn.
    return cid.startswith(own) or own.startswith(cid) if own and re.fullmatch(r"[0-9a-f]{12,64}", cid) else name == SELF_CONTAINER


def containers(machine: dict[str, Any]) -> list[dict[str, Any]]:
    rows = (query(machine, "{ docker { containers { id names image state status } } }", timeout=40).get("docker") or {}).get("containers") or []
    items = [{"id": r["id"], "name": str((r.get("names") or [""])[0]).lstrip("/"), "image": r.get("image") or "",
              "state": str(r.get("state") or "").lower(), "status": r.get("status") or ""} for r in rows]
    return [{**c, "self": _is_hub(c["id"], c["name"])} for c in items]


def _container(machine: dict[str, Any], name: str) -> dict[str, Any]:
    found = next((c for c in containers(machine) if c["name"] == name), None)
    if not found:
        raise ValueError(f"Containeren {name} findes ikke på {machine['name']}")
    return found


def logs(machine: dict[str, Any], name: str, tail: int) -> str:
    data = query(machine, "query($id: PrefixedID!, $n: Int) { docker { logs(id: $id, tail: $n) { lines { timestamp message } } } }",
                 {"id": _container(machine, name)["id"], "n": tail}, timeout=40)
    lines = ((data.get("docker") or {}).get("logs") or {}).get("lines") or []
    return "\n".join(f"{str(x.get('timestamp') or '')[:19]} {x.get('message') or ''}".strip() for x in lines)


def action(machine: dict[str, Any], name: str, what: str) -> None:
    if what not in ACTIONS:
        raise ValueError("Ukendt handling")
    found = _container(machine, name)
    if found["self"]:
        raise ValueError("Hubben kan ikke stoppe sig selv herfra. Brug Opdateringer.")
    cid = found["id"]

    def run(step: str) -> None:
        done = query(machine, f"mutation($id: PrefixedID!) {{ docker {{ {step}(id: $id) {{ id state }} }} }}", {"id": cid}, timeout=90, whole=True)
        if not (done.get("docker") or {}).get(step):
            raise RuntimeError(f"Unraid svarede ikke på, om {name} blev {DONE[step]}")

    try:
        run(what)
    except RuntimeError as exc:
        if what != "restart" or "Cannot query field" not in str(exc):
            raise
        run("stop")  # ældre Unraid har ikke genstart
        run("start")
    # Et ja er ikke nok: der ses efter, om det også skete.
    until = time.monotonic() + SETTLE_S
    while (_container(machine, name)["state"] == "running") == (what == "stop"):
        if time.monotonic() > until:
            raise RuntimeError(f"Unraid sagde ja, men {name} kører stadig" if what == "stop" else f"{name} blev {DONE[what]}, men kører ikke. Se dens log.")
        time.sleep(1)


# --- Kommandoen `maskine <id> …` ---

HELP = ("containere | log <navn> [linjer] | start <navn> | stop <navn> | genstart <navn> | vms | "
        "'{ …GraphQL… }' til alt andet, Unraids API kan")


def command(machine: dict[str, Any], args: list[str]) -> int:
    text = " ".join(args).strip()
    word, *rest = text.split() or [""]
    if text.startswith(("{", "query", "mutation")):
        print(json.dumps(query(machine, text, timeout=120, whole=text.startswith("mutation")), indent=1, ensure_ascii=False))
    elif word == "containere":
        for c in sorted(containers(machine), key=lambda c: (c["state"] != "running", c["name"].lower())):
            print("\t".join((c["name"], c["state"], c["status"], c["image"])))
    elif word == "log" and rest:
        tail = max(10, min(2000, int(rest[1]) if len(rest) > 1 and rest[1].isdigit() else 200))
        print(logs(machine, rest[0], tail))
    elif word in ("start", "stop", "genstart") and len(rest) == 1:
        action(machine, rest[0], "restart" if word == "genstart" else word)
        print("OK")
    elif word == "vms":
        for v in ((query(machine, "{ vms { domains { name state } } }").get("vms") or {}).get("domains") or []):
            print(f"{v['name']}\t{str(v['state']).lower()}")
    else:
        raise ValueError(f"{machine['name']} er en Unraid-server med nøgle og har ingen kommandolinje. Brug: maskine {machine['id']} {HELP}")
    return 0
