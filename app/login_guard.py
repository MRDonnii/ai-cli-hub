"""Værn mod at gætte adgangskoden: efter nogle forkerte ventes der, længere for hver gang, og aldrig mere end fem minutter.

Der tælles tre steder på én gang, så ingen kan slippe udenom ved at skifte afsender:
- den, der prøver. Bag en proxy er det den afsender, proxyen selv har skrevet på,
- den forbindelse, kaldet kom ad. Den kan ikke forfalskes, så her stoppes en, der finder på nye afsendere,
- alle tilsammen, mod mange maskiner på én gang.
Browsere, der har været logget ind før, har deres egen tæller og mærker ikke de andre. Så en fremmed kan ikke lukke ejeren ude.
"""
from __future__ import annotations

import asyncio
import ipaddress
import math
import time
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException
from fastapi.requests import HTTPConnection

from app import push, security_log, sprog
from app.auth import CALLER, WrongPassword, client_ip, known_device

# Forkerte, før der ventes, den første ventetid, den længste, og hvor længe der går, før én forkert er glemt. Alt i sekunder.
ONE = (5, 10, 300, 600)
SUBNET = (20, 5, 60, 120)
LINE = (40, 5, 60, 120)
ALL = (300, 1, 15, 15)
TELL_EVERY = 3600

_tries: dict[str, list[float]] = {}  # hvem -> [forkerte, vent til, sidst]
_slots = asyncio.Semaphore(2)  # en adgangskode er tung at regne ud, så mange på én gang ville standse resten
_told = float("-inf")
_tasks: set[asyncio.Task[Any]] = set()


def sender(conn: HTTPConnection) -> tuple[str, str]:
    """Hvem der prøver, og den forbindelse, kaldet kom ad.

    Stoler kun på X-Forwarded-For / X-Real-IP gennem auth.client_ip(), dvs. når kaldet kommer fra en betroet proxy.
    """
    line = conn.client.host if conn.client else ""
    who = client_ip(conn) or line
    try:
        ip = ipaddress.ip_address(who)
        if ip.version == 6 and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
            who = str(ip)
        elif ip.version == 6 and ip.is_global:
            # Med IPv6 har én forbindelse et helt hav af adresser. De tæller som én.
            who = str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address)
    except ValueError:
        pass
    return who, line


def _claimed(conn: HTTPConnection) -> str:
    """Den adresse, en ukendt proxy siger, kaldet kommer fra. Den kan være opdigtet, så den lemper kun, den giver intet."""
    chain = [part.strip()[:60] for part in ",".join(conn.headers.getlist("x-forwarded-for")).split(",") if part.strip()]
    return chain[-1] if chain else (conn.headers.get("x-real-ip") or "").strip()[:60]


def _subnet(who: str) -> str:
    try:
        ip = ipaddress.ip_address(who)
    except ValueError:
        return ""
    if ip.version == 4:
        return str(ipaddress.ip_network(f"{ip}/24", strict=False))
    return str(ipaddress.ip_network(f"{ip}/48", strict=False))


def _count(key: str, limit: tuple[int, int, int, int], now: float) -> int:
    """Forkerte, der endnu ikke er glemt."""
    n, _until, last = _tries.get(key, (0, 0, now))
    return max(0, int(n) - int((now - last) / limit[3]))


def _miss(key: str, limit: tuple[int, int, int, int], now: float) -> None:
    n = _count(key, limit, now) + 1
    free, first, longest, _ = limit
    wait = min(longest, first * 2 ** min(20, n - free)) if n >= free else 0
    _tries[key] = [n, now + wait, now]


def _undo(key: str, limit: tuple[int, int, int, int], now: float) -> None:
    n = _count(key, limit, now) - 1
    if n > 0:
        _tries[key] = [n, 0, now]
    else:
        _tries.pop(key, None)


def _left(keys: dict[str, Any], now: float) -> int:
    return max(0, *(math.ceil(_tries[k][1] - now) for k in keys if k in _tries), 0)


def _words(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    parts = [f"{minutes} minut{'ter' if minutes > 1 else ''}"] if minutes else []
    return " og ".join([*parts, *([f"{rest} sekund{'er' if rest != 1 else ''}"] if rest else [])])


def _tidy(now: float) -> None:
    if len(_tries) > 2000:
        for key in [k for k, (_n, until, last) in _tries.items() if now > until and now - last > 600]:
            _tries.pop(key, None)


def _tell(who: str) -> None:
    global _told
    if time.monotonic() - _told < TELL_EVERY:
        return
    _told = time.monotonic()
    print(f"[AI-CLI-Hub] Flere forkerte adgangskoder fra {who}", flush=True)
    task = asyncio.create_task(push.tell(sprog.pick("Forkert adgangskode til hubben", "Wrong password for the hub"), sprog.pick(
        f"Der er prøvet flere gange fra {who}. Er det ikke dig, så brug en lang adgangskode. Der skal ventes længere for hvert forsøg.",
        f"There have been several attempts from {who}. If it isn't you, use a long password. The wait gets longer with every attempt."), "adgangskode"))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def guarded(conn: HTTPConnection, check: Callable[..., Any], *args: Any, inside: str = "") -> Any:
    """Kører `check` i en tråd og tæller, når den melder WrongPassword. `inside`: loginnet hos en, der allerede er inde."""
    who, line = await asyncio.to_thread(sender, conn)  # kan spørge Tailscale
    known = await asyncio.to_thread(known_device, conn)
    if inside or known:
        keys = {f"inde {inside}" if inside else f"kendt {known}": ONE}
    else:
        # Kommer kaldet gennem en proxy, hubben ikke kender, deler alle dens brugere én adresse. Så må én, der gætter løs, ikke
        # spærre lige så hårdt for ejeren: den fælles grænse er lempelig, og den, proxyen peger på, har sin egen.
        said = _claimed(conn) if who == line else ""
        shared = bool(said) and said != line
        keys = {f"en {line} {who}": LINE if shared else ONE, "alle": ALL}
        if shared:
            keys[f"siger {line} {said}"] = ONE
        elif net := _subnet(who):
            keys[f"net {net}"] = SUBNET
        if who != line:
            keys[f"vej {line}"] = LINE
    now = time.monotonic()
    if left := _left(keys, now):
        security_log.record("login_throttled", ip=who, ok=False, detail={"retry_after": left}, every=60)
        raise HTTPException(status_code=429, detail=f"Der er skrevet en forkert adgangskode for mange gange. Prøv igen om {_words(left)}.", headers={"Retry-After": str(left)})
    CALLER.set(who)  # følger med ind i tråden
    _tidy(now)
    # Forsøget tæller med det samme, så hundrede på én gang ikke når igennem, før det første er regnet ud.
    for key, limit in keys.items():
        _miss(key, limit, now)
    try:
        async with _slots:
            answer = await asyncio.to_thread(check, *args)
    except WrongPassword as exc:
        if left := _left(keys, time.monotonic()):
            _tell(who or "en ukendt")
            exc.headers = {"Retry-After": str(left)}
        raise
    except BaseException:  # koden var rigtig, men noget andet gik galt
        for key, limit in keys.items():
            _undo(key, limit, now)
        raise
    for key, limit in keys.items():
        if limit is ONE:
            _tries.pop(key, None)
        else:
            _undo(key, limit, now)
    return answer
