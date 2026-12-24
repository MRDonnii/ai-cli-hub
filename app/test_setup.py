"""Den faste Windows og Linux til afprøvning: installeres med ét tryk fra hubben, eller af en agent, når brugeren har sagt ja.

Selve maskinerne laves af app/vms.py. Her vælges serveren og størrelsen, så ingen skal tage stilling til det.
"""
from __future__ import annotations

import fcntl
import posixpath
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app import machines_manager as mm
from app import vms

FIXED = {"windows": "win11", "linux": "ubuntu"}
# Målt på rigtige installationer: hvad den fylder, og hvor længe den tager. Afhænger af server og internet.
SIZE = {"windows": ("ca. 20 GB", "20-40 minutter"), "linux": ("ca. 3 GB", "et par minutter")}


def _hosts() -> list[dict[str, Any]]:
    """Servere med Docker. Den, hubben selv kører på, først."""
    return sorted((m for m in mm._load() if m.get("docker")), key=lambda m: not mm.is_local(m))


def _have(mid: str) -> list[dict[str, Any]]:
    """Maskinerne på en server, også dem, der først lige er bestilt."""
    found = {v["name"]: v for v in vms.list_vms(mid, probe=False)}
    for name, note in vms._state(mid).items():
        job = note.get("job") or {}
        if job.get("action") == "create":
            found.setdefault(name, {**job["vm"], "name": name, "host": mid, "state": "creating", "error": job.get("error", "")})
    return list(found.values())


def _existing(family: str) -> dict[str, Any] | None:
    hosts = _hosts()

    def ask(m: dict[str, Any]) -> list[dict[str, Any]] | Exception:
        try:
            return _have(m["id"])
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            return exc

    if not hosts:
        return None
    with ThreadPoolExecutor(max_workers=min(8, len(hosts))) as pool:
        answers = list(pool.map(ask, hosts))
    mine = [v for a in answers if isinstance(a, list) for v in a if v.get("family") == family]
    for m, a in zip(hosts, answers):
        if not mine and isinstance(a, Exception) and vms._state(m["id"]):
            raise RuntimeError(f"{m['name']} kan ikke nås lige nu, og den har testmaskiner fra før. Prøv igen, når den er tændt.")
    # Er der flere, så den faste (Windows 11, Ubuntu) først og en, der gik galt, til sidst
    return min(mine, key=lambda v: (bool(v.get("error")) and v["state"] == "creating", v.get("system") != FIXED[family]), default=None)


def _place(family: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Den første server, der kan, med dens tal og den størrelse, maskinen får."""
    system, why = vms.SYSTEMS[FIXED[family]], []
    for m in _hosts():
        try:
            info = vms.host_info(m["id"])
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            why.append(f"{m['name']}: {exc}")
            continue
        ram = min(system["ram"], int(info["ram_free"] - info["spare"]))
        need = min(system["disk"], 40) + 10
        if not info["kvm"]:
            why.append(f"{m['name']} har ikke virtualisering slået til. Slå Intel VT-x eller AMD SVM til i BIOS.")
        elif ram < min(4, system["ram"]):
            why.append(f"{m['name']} har kun {info['ram_free']:.0f} GB ledig hukommelse. {system['name']} skal bruge mindst 4 GB og {info['spare']} GB i overskud.")
        elif not (roomy := [d for d in info["disks"] if d["free_gb"] >= need]):
            why.append(f"{m['name']} har ikke {need} GB ledig disk.")
        else:
            # Samme sted som dem, der er der i forvejen, når der er plads
            used = {posixpath.dirname(str(v.get("storage") or "")) for v in _quiet(m["id"])}
            place = next((d["suggest"] for d in roomy if d["suggest"] in used), roomy[0]["suggest"])
            return m, info, {"storage": place, "ram": ram, "disk": system["disk"], "cpu": max(1, min(system["cpu"], info["cpu"] // 2 or 1))}
    raise ValueError(" ".join(why) or "Der er ingen server at lægge den på endnu. Brugeren kan installere den i hubben under Maskiner.")


def family_of(text: str) -> str:
    text = text.lower()
    found = next((f for f, s in FIXED.items() if text in (f, s)), "")
    if not found:
        raise ValueError("Vælg windows eller linux")
    return found


def install(family: str, language: str = "da", use_local: bool = False, later: bool = False) -> dict[str, Any]:
    """Finder den faste maskine eller laver den. `later`: hubben laver den, for kommandoen, der bad om det, kan stoppe forinden."""
    family = family_of(family)
    mm.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(mm.DATA_DIR / "vm-install.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # to, der beder om den samtidig, må ikke få hver sin
        if use_local and not _hosts() and mm.local_available():
            mm.add_machine({"kind": "local", "name": ""})
        if have := _existing(family):
            again = bool(have.get("error")) and have["state"] == "creating"
            if again and later:
                vms._remember(have["host"], have["name"], job={**vms._state(have["host"])[have["name"]]["job"], "error": ""})
            elif again:
                vms.start_action(have["host"], have["name"], "start")
            return {"name": have["name"], "host": have["host"], "new": again}
        machine, _info, size = _place(family)
        made = vms.create_vm(machine["id"], {"system": FIXED[family], "language": language, **size}, later=later)
        return {**made, "host": machine["id"], "new": True}


def offer() -> dict[str, Any]:
    """Til siden: kan der laves testmaskiner her, og hvad koster det."""
    hosts = _hosts()
    return {"possible": bool(hosts) or mm.local_available(), "needs_ok": not hosts,
            "systems": [{"family": f, "name": vms.SYSTEMS[s]["name"], "size": SIZE[f][0], "time": SIZE[f][1]} for f, s in FIXED.items()]}


def question(family: str) -> str:
    """Det, agenten skal have et ja til, før den installerer."""
    machine, info, size = _place(family)
    name = vms.SYSTEMS[FIXED[family]]["name"]
    return (f"{name} er ikke installeret endnu. Spørg først brugeren, og brug din mulighed for at vise valg, hvis du har den:\n"
            f"  Må jeg installere {name} til afprøvning? Den lægges på {machine['name']}, fylder {SIZE[family][0]} og er klar om {SIZE[family][1]}. "
            f"Den bruger {size['ram']} GB hukommelse, men kun mens den er tændt, og den slukker selv.\n"
            f"Siger brugeren ja, så skriv: testmaskine install {family} --ja")


def wait(name: str, seconds: int, say) -> bool:
    """Venter på en maskine, der er ved at blive installeret. Skriver hvert nyt trin."""
    limit, last = time.monotonic() + seconds, ""
    while True:
        vm = next((v for m in _hosts() for v in _quiet(m["id"]) if name in (v["name"], v.get("title"), v["name"].removeprefix(vms.PREFIX))), None)
        if not vm:
            raise ValueError(f"Fandt ikke testmaskinen {name}")
        if vm["state"] == "creating":
            if vm.get("error"):
                raise RuntimeError(vm["error"])
            step = "Henter og opretter"
        else:
            live = next((v for v in vms.overview(vm["host"]) if v["name"] == vm["name"]), {})
            if live.get("ready"):
                return True
            if live.get("error"):
                raise RuntimeError(live["error"])
            if live.get("state") == "exited" and vms._installed(vm["host"], vm["name"]):
                return True  # færdig og slukket igen. Den tænder, når den bliver brugt.
            step = live.get("step") or "Starter"
        if step != last:
            say(step)
            last = step
        if time.monotonic() >= limit:
            return False
        time.sleep(min(10, max(1, limit - time.monotonic())))


def _quiet(mid: str) -> list[dict[str, Any]]:
    try:
        return _have(mid)
    except (RuntimeError, ValueError, KeyError, OSError):
        return []
