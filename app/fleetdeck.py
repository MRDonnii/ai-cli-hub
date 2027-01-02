"""FleetDeck-servere med en API-nøgle i stedet for SSH. Nøglen ligger i hubben (machine-secrets) og vises aldrig igen."""
from __future__ import annotations

import ipaddress
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from app import unraid

RUN_AS_VALUES = ("system", "user", "user_admin")
MAC_PLATFORMS = ("mac", "macos", "darwin")
ACTIVE_STATUSES = ("pending", "running", "waiting_user")
HELP = (
    'maskiner | status | scripts | '
    'koer <maskine> [--user|--system|--admin] [--bg] "<kommando>" | '
    'script <maskine> <script> [--bg] | job <id> [--vent]'
)


def clean_url(raw: str) -> str:
    """Adressen på FleetDeck uden sti. http er kun tilladt på det lokale net, for ellers kan nøglen læses undervejs."""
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
        text = ("http://" if guess and unraid._private(guess) else "https://") + text
    try:
        parts = urlsplit(text)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        host, port = "", None
    if not host or parts.scheme not in ("http", "https") or parts.username or any(c in host for c in " \\%"):
        raise ValueError("Skriv adressen på din FleetDeck, f.eks. https://fleetdeck.eksempel.dk eller 192.168.1.20:8585")
    if parts.scheme == "http" and not unraid._private(host):
        raise ValueError("Adressen skal begynde med https://, når serveren ikke er på dit eget net. Ellers kan nøglen læses undervejs.")
    return f"{parts.scheme}://{f'[{host}]' if ':' in host else host}{f':{port}' if port else ''}".lower()


def _key(machine: dict[str, Any]) -> str:
    from app.machines_manager import SECRETS_DIR, MachineError

    try:
        return (SECRETS_DIR / machine["id"]).read_text(encoding="utf-8").strip()
    except OSError:
        raise MachineError("auth", "Nøglen mangler i hubben. Skriv den igen.")


def _api(url: str, key: str, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 20) -> Any:
    """Sender et kald til FleetDecks API uden redirects, så nøglen aldrig sendes til en anden adresse."""
    from app.machines_manager import MachineError

    headers = {"Authorization": f"Bearer {key}", "User-Agent": "AI-CLI-Hub"}
    res: httpx.Response | None = None
    for attempt in range(3):
        try:
            res = httpx.request(
                method,
                f"{url}{path}",
                json=body,
                timeout=timeout,
                follow_redirects=False,
                headers=headers,
            )
        except httpx.ConnectError as exc:
            if "certificate" in str(exc).lower():
                raise MachineError(
                    "offline",
                    "Serverens certifikat kan ikke godkendes. Brug den adresse, FleetDeck selv viser, eller http:// på dit eget net.",
                )
            raise MachineError("offline", "FleetDeck svarer ikke på adressen")
        except httpx.HTTPError:
            raise MachineError("offline", "FleetDeck svarede ikke i tide")
        if res.status_code == 429 and attempt < 2:
            raw_after = res.headers.get("Retry-After", "")
            try:
                wait_s = max(0.5, min(5.0, float(raw_after)))
            except ValueError:
                wait_s = 1.0
            time.sleep(wait_s)
            continue
        break
    assert res is not None
    if res.is_redirect:
        raise MachineError("offline", f"FleetDeck sender videre til {unraid.clean_host(res.headers.get('location', ''))}. Brug den adresse i stedet.")
    if res.status_code == 401:
        raise MachineError("auth", "FleetDeck kender ikke nøglen")
    if res.status_code == 403:
        raise MachineError(
            "denied",
            "Nøglen har ikke lov til fjernstyring i FleetDeck. Lav en nøgle med fjernadgang under Indstillinger, Adgang for programmer.",
        )
    try:
        data = res.json()
    except ValueError:
        data = None
    not_fleet = MachineError("offline", f"Der svarer noget på adressen, men det er ikke FleetDecks API (svar {res.status_code}).")
    if res.status_code >= 400:
        if isinstance(data, dict):
            msg = str(data.get("error") or data.get("detail") or data.get("message") or "").strip()
            if msg:
                raise RuntimeError(f"FleetDeck svarede: {msg[:300]}")
        raise not_fleet
    if data is None:
        raise not_fleet
    return data


def _req(machine: dict[str, Any], method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 20) -> Any:
    return _api(machine["url"], _key(machine), method, path, body=body, timeout=timeout)


def _norm_machines(rows: Any) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    out = [
        {
            "id": r["id"],
            "name": str(r.get("name") or ""),
            "platform": str(r.get("platform") or "").lower(),
            "online": bool(r.get("online")),
        }
        for r in rows
        if isinstance(r, dict) and "id" in r
    ]
    return sorted(out, key=lambda x: (not x["online"], x["name"].lower()))


def detect(url: str, key: str) -> dict[str, Any]:
    """Prøver nøglen mod fjernstyrings-API'et og returnerer version + maskiner."""
    from app.machines_manager import MachineError

    rows = _api(url, key, "GET", "/api/remote/machines", timeout=15)
    if not isinstance(rows, list) or any(not isinstance(r, dict) or "id" not in r or "name" not in r for r in rows):
        raise MachineError("offline", "Adressen svarer, men det ligner ikke FleetDecks fjernstyrings-API. Er det den rigtige adresse?")
    version = ""
    try:
        st = _api(url, key, "GET", "/api/kontrolrum/status", timeout=6)
        if isinstance(st, dict):
            version = str(st.get("version") or "")
    except (RuntimeError, OSError):
        pass
    return {"version": version, "machines": _norm_machines(rows)}


def probe(machine: dict[str, Any]) -> dict[str, Any]:
    key = _key(machine)
    rows = _api(machine["url"], key, "GET", "/api/remote/machines", timeout=12)
    if not isinstance(rows, list):
        from app.machines_manager import MachineError

        raise MachineError("offline", "FleetDeck svarede med uventede data")
    ms = _norm_machines(rows)
    version = ""
    try:
        st = _api(machine["url"], key, "GET", "/api/kontrolrum/status", timeout=6)
        if isinstance(st, dict):
            version = str(st.get("version") or "")
    except (RuntimeError, OSError):
        pass
    return {
        "fleet_total": len(ms),
        "fleet_online": sum(1 for x in ms if x["online"]),
        "fleet_version": version,
        "fleet_machines": ms,
    }


def list_remote_machines(machine: dict[str, Any]) -> list[dict[str, Any]]:
    rows = _req(machine, "GET", "/api/remote/machines", timeout=15)
    if not isinstance(rows, list):
        raise RuntimeError("FleetDeck returnerede ikke en maskinliste")
    return _norm_machines(rows)


def list_scripts(machine: dict[str, Any]) -> list[dict[str, Any]]:
    rows = _req(machine, "GET", "/api/remote/scripts", timeout=15)
    if not isinstance(rows, list):
        return []
    return [
        {"id": r["id"], "name": str(r.get("name") or ""), "runAs": str(r.get("runAs") or "")}
        for r in rows
        if isinstance(r, dict) and "id" in r
    ]


def overview(machine: dict[str, Any]) -> dict[str, Any]:
    """Henter live maskiner samt best-effort scripts og status til UI-arket."""
    key = _key(machine)
    rows = _api(machine["url"], key, "GET", "/api/remote/machines", timeout=15)
    if not isinstance(rows, list):
        raise RuntimeError("FleetDeck returnerede ikke en maskinliste")
    ms = _norm_machines(rows)
    scripts: list[dict[str, Any]] = []
    status: dict[str, Any] | None = None
    try:
        srows = _api(machine["url"], key, "GET", "/api/remote/scripts", timeout=10)
        if isinstance(srows, list):
            scripts = [
                {"id": r["id"], "name": str(r.get("name") or ""), "runAs": str(r.get("runAs") or "")}
                for r in srows
                if isinstance(r, dict) and "id" in r
            ]
    except (RuntimeError, OSError):
        pass
    try:
        st = _api(machine["url"], key, "GET", "/api/kontrolrum/status", timeout=8)
        if isinstance(st, dict):
            status = st
    except (RuntimeError, OSError):
        pass
    return {"machines": ms, "scripts": scripts, "status": status}


def resolve_target(rows: list[dict[str, Any]], query: str) -> dict[str, Any]:
    q = str(query or "").strip()
    hits = (
        [m for m in rows if str(m["id"]) == q or m["name"].lower() == q.lower()]
        or [m for m in rows if q.lower() in m["name"].lower()]
    )
    if len(hits) != 1:
        avail = ", ".join(f"{m['id']}={m['name']}" for m in rows)
        raise ValueError(f"Maskinen '{query}' er ikke entydig. Tilgængelige: {avail}")
    return hits[0]


def poll_job(machine: dict[str, Any], job_id: int, *, wait: bool = False, max_wait_s: int = 300) -> dict[str, Any]:
    jid = int(job_id)
    deadline = time.monotonic() + max(1, int(max_wait_s))
    delay = 0.8
    while True:
        data = _req(machine, "GET", f"/api/remote/jobs/{jid}", timeout=20)
        if not isinstance(data, dict):
            raise RuntimeError("FleetDeck returnerede et uventet job-svar")
        status = str(data.get("status") or "").lower()
        if not wait or status not in ACTIVE_STATUSES or time.monotonic() >= deadline:
            return data
        time.sleep(delay)
        delay = min(2.0, delay + 0.3)


def run_command(
    machine: dict[str, Any],
    target_query: str,
    body: str,
    *,
    run_as: str = "auto",
    name: str = "",
    timeout_min: int = 30,
    wait: bool = True,
    max_wait_s: int = 300,
) -> dict[str, Any]:
    if not str(body or "").strip():
        raise ValueError("Skriv en kommando, der skal køres")
    target = resolve_target(list_remote_machines(machine), target_query)
    if not target.get("online"):
        raise RuntimeError(f"Maskinen '{target['name']}' er offline i FleetDeck lige nu.")
    if run_as == "auto":
        resolved_run_as = "user" if target.get("platform") in MAC_PLATFORMS else "system"
    else:
        resolved_run_as = str(run_as)
    if resolved_run_as not in RUN_AS_VALUES:
        raise ValueError(f"Ugyldig runAs: {resolved_run_as}")
    title = (name or str(body).splitlines()[0]).strip()[:80] or "Kommando"
    payload = {
        "machineId": target["id"],
        "name": title,
        "body": body,
        "runAs": resolved_run_as,
        "timeoutMin": max(1, min(int(timeout_min), 240)),
    }
    started = _req(machine, "POST", "/api/remote/run", body=payload, timeout=20)
    if not isinstance(started, dict) or "jobId" not in started:
        raise RuntimeError("FleetDeck returnerede intet job-id")
    job_id = int(started["jobId"])
    if not wait:
        return {"job_id": job_id, "machine": target["name"], "status": "pending"}
    return poll_job(machine, job_id, wait=True, max_wait_s=max_wait_s)


def run_script(
    machine: dict[str, Any],
    target_query: str,
    script_query: str,
    *,
    run_as: str | None = None,
    timeout_min: int = 30,
    wait: bool = True,
    max_wait_s: int = 300,
) -> dict[str, Any]:
    target = resolve_target(list_remote_machines(machine), target_query)
    if not target.get("online"):
        raise RuntimeError(f"Maskinen '{target['name']}' er offline i FleetDeck lige nu.")
    scripts = list_scripts(machine)
    q = str(script_query or "").strip()
    hits = (
        [s for s in scripts if str(s["id"]) == q or s["name"].lower() == q.lower()]
        or [s for s in scripts if q.lower() in s["name"].lower()]
    )
    if len(hits) != 1:
        avail = ", ".join(f"{s['id']}={s['name']}" for s in scripts)
        raise ValueError(f"Scriptet '{script_query}' er ikke entydigt. Tilgængelige: {avail}")
    payload: dict[str, Any] = {
        "machineId": target["id"],
        "scriptId": hits[0]["id"],
        "timeoutMin": max(1, min(int(timeout_min), 240)),
    }
    if run_as is not None:
        if run_as not in RUN_AS_VALUES:
            raise ValueError(f"Ugyldig runAs: {run_as}")
        payload["runAs"] = run_as
    started = _req(machine, "POST", "/api/remote/run", body=payload, timeout=20)
    if not isinstance(started, dict) or "jobId" not in started:
        raise RuntimeError("FleetDeck returnerede intet job-id")
    job_id = int(started["jobId"])
    if not wait:
        return {"job_id": job_id, "machine": target["name"], "script": hits[0]["name"], "status": "pending"}
    return poll_job(machine, job_id, wait=True, max_wait_s=max_wait_s)


# --- Kommandoen `maskine <id> …` ---

def _parse_flags(tokens: list[str], default_run_as: str | None) -> tuple[str | None, bool, int, list[str]]:
    """Parser kun kendte flag før selve kommandoen, så f.eks. `ls -la` aldrig pilles ved."""
    run_as = default_run_as
    bg = False
    timeout_min = 30
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        if tok == "--user":
            run_as = "user"
        elif tok == "--system":
            run_as = "system"
        elif tok == "--admin":
            run_as = "user_admin"
        elif tok == "--bg":
            bg = True
        elif tok == "--timeout":
            if i + 1 >= len(tokens) or not tokens[i + 1].isdigit():
                raise ValueError("Brug --timeout <minutter>")
            timeout_min = max(1, min(int(tokens[i + 1]), 240))
            i += 1
        elif tok.startswith("--timeout=") and tok.split("=", 1)[1].isdigit():
            timeout_min = max(1, min(int(tok.split("=", 1)[1]), 240))
        else:
            break
        i += 1
    return run_as, bg, timeout_min, tokens[i:]


def _print_job_result(res: dict[str, Any]) -> int:
    import sys

    output = res.get("output")
    if output:
        print(output, end="" if str(output).endswith("\n") else "\n")
    status = str(res.get("status") or "").lower()
    if status == "success":
        return 0
    exit_code = res.get("exitCode")
    if isinstance(exit_code, int) and exit_code != 0:
        return exit_code
    if status in ACTIVE_STATUSES:
        print(f"Job {res.get('id', '')} kører stadig ({status}).", file=sys.stderr)
        return 124
    return 1


def command(machine: dict[str, Any], args: list[str]) -> int:
    import sys

    word = args[0] if args else "maskiner"
    rest = args[1:] if args else []

    if word == "maskiner" and not rest:
        for m in list_remote_machines(machine):
            state = "tændt" if m["online"] else "slukket"
            print("\t".join([str(m["id"]), m["name"], m["platform"] or "-", state]))
        return 0

    if word == "status" and not rest:
        try:
            st = _req(machine, "GET", "/api/kontrolrum/status", timeout=10)
        except (RuntimeError, OSError):
            st = None
        if isinstance(st, dict):
            ver = st.get("version") or "-"
            ms = st.get("machines") or {}
            jobs = st.get("jobs") or {}
            alerts = st.get("alerts")
            alert_count = len(alerts) if isinstance(alerts, list) else int(alerts or 0) if isinstance(alerts, (int, float)) else 0
            print(f"FleetDeck {ver}")
            print(f"Maskiner: {ms.get('online', 0)}/{ms.get('total', 0)} tændt, {ms.get('offline', 0)} slukket, {ms.get('busy', 0)} i gang")
            print(f"Jobs: {jobs.get('running', 0)} kører, {jobs.get('queued', 0)} i kø, {jobs.get('failed24h', 0)} fejlet (24t)")
            print(f"Alarmer: {alert_count}")
        else:
            ms = list_remote_machines(machine)
            online = sum(1 for m in ms if m["online"])
            print(f"Maskiner: {online}/{len(ms)} tændt")
        return 0

    if word == "scripts" and not rest:
        for s in list_scripts(machine):
            print("\t".join([str(s["id"]), s["name"], s["runAs"] or "-"]))
        return 0

    if word == "koer" and len(rest) >= 2:
        target_q = rest[0]
        run_as, bg, timeout_min, cmd_tokens = _parse_flags(rest[1:], default_run_as="auto")
        cmd_body = " ".join(cmd_tokens).strip()
        if not cmd_body:
            raise ValueError(f'Brug: maskine {machine["id"]} koer <maskine> [--user|--system|--admin] [--bg] "<kommando>"')
        res = run_command(machine, target_q, cmd_body, run_as=run_as or "auto", timeout_min=timeout_min, wait=not bg)
        if bg:
            print(f"job {res['job_id']} startet på {res['machine']}")
            return 0
        return _print_job_result(res)

    if word == "script" and len(rest) >= 2:
        target_q = rest[0]
        run_as, bg, timeout_min, script_tokens = _parse_flags(rest[1:], default_run_as=None)
        script_q = " ".join(script_tokens).strip()
        if not script_q:
            raise ValueError(f"Brug: maskine {machine['id']} script <maskine> <script> [--bg]")
        res = run_script(machine, target_q, script_q, run_as=run_as, timeout_min=timeout_min, wait=not bg)
        if bg:
            print(f"job {res['job_id']} startet på {res['machine']}")
            return 0
        return _print_job_result(res)

    if word == "job" and rest and rest[0].isdigit():
        job_id = int(rest[0])
        wait = "--vent" in rest[1:]
        res = poll_job(machine, job_id, wait=wait)
        status = str(res.get("status") or "").lower()
        code = res.get("exitCode")
        print(f"job {res.get('id', job_id)}\t{status}\texit={code if code is not None else '-'}")
        output = res.get("output")
        if output:
            print(output, end="" if str(output).endswith("\n") else "\n")
        if status == "success":
            return 0
        if isinstance(code, int) and code != 0:
            return code
        if status in ACTIVE_STATUSES:
            if wait:
                print(f"Job {job_id} kører stadig ({status}).", file=sys.stderr)
                return 124
            return 0
        return 1

    raise ValueError(f"{machine['name']} er en FleetDeck-server. Brug: maskine {machine['id']} {HELP}")
