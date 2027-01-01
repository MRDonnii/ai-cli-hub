"""Planlagt brug af en gemt nulstilling, så den ikke går til spilde, mens ejeren sover.

Ejeren lægger selv planen, én pr. konto, og den gælder én bestemt nulstilling. ChatGPT's eget program kan bruge den, og hos
Claude gør claude_reset.py det. Kan hubben ikke se, hvilken det er, er planen en påmindelse på telefonen med et link.
»Brug nu« er en plan, der gælder med det samme, så den har de samme sikringer.

Højst én gang: tilstanden gemmes før kaldet, og nøglen regnes ud af nulstillingen selv. Et nyt forsøg på den samme
nulstilling har derfor altid den samme nøgle, også efter en genstart, eller hvis planen er rettet eller lagt om."""
from __future__ import annotations

import asyncio
import contextlib
import math
import os
import secrets
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app import account_names, accounts, app_projects, auth, claude_reset, filer, guests, handover, push, sprog, usage_manager

FILE = Path(os.environ.get("AI_HUB_DATA_DIR", "/data")) / "reset_plans.json"
BEFORE = 15 * 60  # så længe før udløb foreslås det
LEASE = 120  # så længe kan ét forsøg højst vare. Først derefter må en anden udgave af hubben tage over
READ_S, USE_S = 20, 45
WAITS = (60, 120, 180, 240, 240)  # pauser mellem forsøgene
MARGIN = 120  # senest så længe før udløb kan der vælges. Tæt på udløb kan den ikke nå at blive brugt
LATE = 3600  # kender hubben ikke udløbet, må den højst være så meget for sent på den
LAST = 45  # sidste forsøg ligger mindst så længe før udløb
LIMIT_EVERY, LIMIT_AGAIN = 180, 600
SHOWN = 3 * 86400  # så længe står resultatet på kortet
LINKS = {"claude": "https://clau.de/reset", "codex": "https://chatgpt.com/#settings/Usage"}
OPEN = ("waiting", "trying")
_FIELDS = {"id", "at", "uses", "credit", "expires", "early", "key", "state", "next", "tries", "calling", "told", "doubt", "count", "done"}

_working: dict[str, asyncio.Task[None]] = {}
_looked: dict[str, float] = {}
_now = time.time
router = APIRouter()


def busy() -> bool:
    return bool(_working)


# --- Det gemte ---

@contextlib.contextmanager
def _edit() -> Iterator[dict[str, Any]]:
    with filer.edit(FILE, {}) as data:
        yield data


def _change(account: str, pid: str, **fields: Any) -> dict[str, Any] | None:
    """None, hvis planen er fjernet eller lagt om imens."""
    with _edit() as plans:
        p = plans.get(account)
        if not p or p["id"] != pid:
            return None
        p.update(fields)
        return dict(p)


def _plans(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Kun de hele. En plan, der er ødelagt, må ikke stå i vejen for de andre, og den kan lægges om eller fjernes."""
    return {a: p for a, p in data.items() if isinstance(p, dict) and _FIELDS <= p.keys() and all(isinstance(p[k], (int, float)) for k in ("at", "next", "tries"))}


def _in_call(p: dict[str, Any]) -> bool:
    return p["state"] == "trying" and bool(p.get("calling")) and p["next"] > _now()


def _name(account: str) -> str:
    return accounts.FAMILIES[accounts.family(account)]["name"]


def _link(account: str) -> str:
    return LINKS.get(accounts.family(account), "")


def _key(account: str, credit: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"ai-cli-hub/nulstilling/{account}/{credit}"))


def decorate(payload: dict[str, Any]) -> dict[str, Any]:
    """Lægger planerne på tallene fra usage_manager. Tallene er delt med andre, så de rettes ikke."""
    plans, subs = _plans(filer.peek(FILE, {})), []
    for s in payload.get("subscriptions") or []:
        account = accounts.key(s.get("chat_provider"))
        if account and (link := _link(account)) and isinstance(s.get("resets"), dict):
            extra: dict[str, Any] = {"plan_uses": accounts.is_codex(account) or bool(s["resets"].get("own"))}
            if (p := plans.get(account)) and (p["state"] in OPEN or _now() - (p.get("done") or 0) < SHOWN):
                extra["plan"] = {k: p.get(k) for k in ("at", "uses", "early", "state", "why", "done", "expires", "doubt")} | {"link": link}
            s = {**s, "resets": {**s["resets"], **extra}}
        subs.append(s)
    return {**payload, "subscriptions": subs}


# --- Udbyderne ---

def _codex(account: str, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
    return app_projects._codex_call(accounts.home(account), method, params, timeout)


async def _credits(account: str, fresh: bool = False) -> dict[str, Any]:
    """Hvad udbyderen har liggende lige nu. rows er None, når de enkelte ikke er kendt."""
    if accounts.is_claude(account):
        return await claude_reset.read(account, fresh)
    found = (await asyncio.to_thread(_codex, account, "account/rateLimits/read", {}, READ_S)).get("rateLimitResetCredits")
    if not isinstance(found, dict):
        raise RuntimeError("Antallet mangler")
    return {"count": int(found.get("availableCount") or 0), "rows": found.get("credits")}


async def _found(account: str) -> dict[str, Any]:
    """Den nulstilling, en ny plan skal gælde: den, der udløber først."""
    claude = accounts.is_claude(account)
    if claude or accounts.is_codex(account):
        try:
            left = await _credits(account)
        except Exception as exc:
            print(f"[AI-CLI-Hub] Gemte nulstillinger kunne ikke læses: {exc!r}", flush=True)
            raise HTTPException(status_code=503, detail=f"{_name(account)} svarede ikke. Prøv igen om lidt.") from None
        ready = [c for c in left["rows"] or [] if c.get("status") == "available" and (not c.get("expiresAt") or c["expiresAt"] > _now())]
        if ready:
            first = min(ready, key=lambda c: (not c.get("usable", True), c.get("expiresAt") or math.inf))
            return {"uses": True, "credit": first["id"], "expires": first.get("expiresAt"), "left": first.get("left"), "label": first.get("label", "")}
        if not claude:
            if left["rows"] is not None or not left["count"]:
                raise HTTPException(status_code=409, detail="Der er ingen gemt nulstilling lige nu.")
            return {"uses": False, "credit": "", "expires": None}  # uden et id kunne det blive en anden, så den bruger hubben ikke selv
    r = await _resets(account)
    if not r:
        raise HTTPException(status_code=503, detail="Tallene kunne ikke hentes. Prøv igen om lidt.")
    if not (r.get("available") or r.get("web_only")):
        raise HTTPException(status_code=409, detail="Der er ingen gemt nulstilling lige nu.")
    at = usage_manager._parse_expiry_value(r.get("expires_at"))
    return {"uses": False, "credit": "", "expires": int(at[0]) if at and at[0] > _now() else None}


async def _numbers(account: str, fresh: bool = False) -> dict[str, Any]:
    found = (await usage_manager.get_usage_overview(force_refresh=fresh))["subscriptions"]
    return next((s for s in found if accounts.key(s.get("chat_provider")) == account), {})


async def _resets(account: str) -> dict[str, Any]:
    s = await _numbers(account)
    r = s.get("resets") or {}
    return r if s.get("status") == "ok" and not s.get("stale_since") and not r.get("stale_since") else {}


async def _at_limit(account: str, fresh: bool = False) -> bool:
    s = await _numbers(account, fresh)
    return s.get("status") == "ok" and not s.get("stale_since") and any(w["used_percent"] >= 100 for w in s.get("windows") or [] if not w.get("model"))


# --- Beskeder ---

def _when(at: float) -> str:
    d, gap = datetime.fromtimestamp(at), (datetime.fromtimestamp(at).date() - datetime.fromtimestamp(_now()).date()).days
    if sprog.english():
        return {0: "at ", 1: "tomorrow at "}.get(gap, f"on {d.day}/{d.month} at ") + d.strftime("%H:%M")
    return {0: "kl. ", 1: "i morgen kl. "}.get(gap, f"den {d.day}/{d.month} kl. ") + d.strftime("%H.%M")


async def _tell(account: str, p: dict[str, Any], da: str, en: str) -> bool:
    name = account_names.full(_name(account), account)
    until = p.get("expires")
    end = sprog.pick(f"Den udløber {_when(until)}. ", f"It expires {_when(until)}. ") if until and until > _now() else ""
    link = _link(account)
    text = sprog.pick(da, en).replace("{end}", end).replace("{link}", link.removeprefix("https://"))
    # Adressen står kun i teksten, når der er noget at gøre. Så kan den også bruges dér, hvor et tryk bare åbner hubben.
    return await push.tell(sprog.pick(f"Nulstilling: {name}", f"Reset: {name}"), text.strip(), topic=f"nulstilling-{account}", link=link if "{link}" in da else "")


# --- Kørsel ---

async def tick() -> None:
    """Kaldes hvert 20. sekund i den udgave af hubben, der er i brug. Arbejdet ligger for sig, så andre opgaver ikke venter på det."""
    now = _now()
    for account, p in _plans(filer.read(FILE, {})).items():
        if account in _working or handover.resting():
            continue
        if accounts.gone(account):
            with _edit() as plans:
                plans.pop(account, None)
            continue
        if accounts.is_paused(account):
            continue
        due = (p["state"] == "waiting" and p["at"] <= now) or (p["state"] == "trying" and p["next"] <= now)
        early = not due and p["state"] == "waiting" and p["early"] and p["next"] <= now and now - _looked.get(account, 0) >= LIMIT_EVERY
        if early:
            _looked[account] = now
        if due or early:
            _working[account] = asyncio.create_task(_go(account, p["id"], early))


async def _go(account: str, pid: str, early: bool) -> None:
    try:
        if early and not await _at_limit(account):
            return
        if p := await _claim(account, pid):
            await (_use if p["uses"] else _remind)(account, p)
    except Exception as exc:
        print(f"[AI-CLI-Hub] Planlagt nulstilling: {exc!r}", flush=True)
    finally:
        _working.pop(account, None)


async def _claim(account: str, pid: str) -> dict[str, Any] | None:
    """Tager forsøget. Det gemmes først, så to udgaver af hubben ikke gør det samme."""
    now = _now()
    with _edit() as plans:
        p = plans.get(account)
        if handover.resting() or not p or p["id"] != pid or p["state"] not in OPEN or (p["state"] == "trying" and p["next"] > now):
            return None
        late = now >= p["expires"] if p["expires"] else p["uses"] and now - p["at"] > LATE
        if late:
            p.update(state="missed", why="doubt" if p["doubt"] else "tried" if p["tries"] else "off", done=int(now), calling=False)
        else:
            p.update(state="trying", next=now + LEASE, tries=p["tries"] + 1, calling=True)
        p = dict(p)
    if not late:
        return p
    gone = ("Nulstillingen er nu udløbet.", "The reset has now expired.") if p["expires"] else ("Se selv efter her: {link}", "Check for yourself here: {link}")
    if p["why"] == "doubt":
        why = ("Hubben fik ikke svar, så den ved ikke, om nulstillingen blev brugt.", "The hub got no answer, so it doesn't know whether the reset was used.")
    elif p["why"] == "off":
        why = ("Det blev ikke nået, for hubben var ikke i gang på det tidspunkt, du valgte.", "It was missed because the hub wasn't running at the time you picked.")
    elif p["uses"]:
        why = ("Det lykkedes ikke at bruge nulstillingen.", "The reset couldn't be used.")
    else:
        why = ("Påmindelsen kunne ikke sendes i tide.", "The reminder couldn't be sent in time.")
    await _tell(account, p, f"{why[0]} {gone[0]}", f"{why[1]} {gone[1]}")
    return None


async def _remind(account: str, p: dict[str, Any]) -> None:
    r: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        r = await asyncio.wait_for(_resets(account), READ_S)
    if r.get("supported") and not r.get("available") and not r.get("web_only"):
        _change(account, p["id"], state="gone", done=int(_now()), calling=False)  # ejeren har selv brugt den
        return
    if await _tell(account, p, "Du har en gemt nulstilling. {end}Brug den her: {link}", "You have a banked reset. {end}Use it here: {link}"):
        _change(account, p["id"], state="reminded", why="", done=int(_now()), calling=False)
        return
    at = _next_try(p)  # ingen enhed tog imod. Det kan kun siges på kortet
    _change(account, p["id"], why="unsent", calling=False, **({"state": "trying", "next": at} if at else {"state": "failed", "done": int(_now())}))


def _there(left: dict[str, Any], p: dict[str, Any]) -> str:
    """Ligger planens nulstilling der stadig? "yes", "no" eller "wait"."""
    mine = next((c for c in left["rows"] or [] if c.get("id") == p["credit"]), None)
    if mine and "left" in mine:  # hos Claude kan den samme bruges flere gange
        return "no" if not mine["left"] or (p["doubt"] and mine["left"] < p["count"]) else "yes"
    if mine:
        return {"redeemed": "no", "redeeming": "wait"}.get(mine.get("status"), "yes")
    if left["rows"] is not None and len(left["rows"]) >= left["count"]:
        return "no"
    # Listen er skåret af. Så siger antallet det, hvis et forsøg gik igennem uden at svare.
    return "no" if not left["count"] or (p["doubt"] and left["count"] < p["count"]) else "yes"


async def _use(account: str, p: dict[str, Any]) -> None:
    pid, claude = p["id"], accounts.is_claude(account)
    try:
        left = await _credits(account, p["doubt"])
        if claude and left["rows"] is None:
            raise RuntimeError("Nulstillingerne mangler i svaret")
    except Exception as exc:
        # Tallene kan være spærret en tid, selv om nulstillingen virker. Er intet sendt endnu, kan det ikke blive to gange
        if not claude or p["doubt"] or not p["count"] or p["tries"] < 3 or _now() < p["at"]:
            return await _again(account, p, "silent", exc)
        left = {"count": p["count"], "rows": [{"id": p["credit"], "left": p["count"], "usable": True}]}
    there = _there(left, p)
    if there == "wait":
        return await _again(account, p, "silent")
    if there == "no" and not p["doubt"]:
        if _change(account, pid, state="gone", why="", done=int(_now()), calling=False):  # brugt et andet sted
            await _tell(account, p, "Nulstillingen var allerede brugt eller væk, så hubben gjorde ikke noget.", "The reset was already used or gone, so the hub did nothing.")
        return
    if there == "yes":
        if handover.resting():  # hubben skifter udgave: den nye tager den om lidt
            _change(account, pid, next=_now(), calling=False, tries=p["tries"] - 1)
            return
        if _now() < p["at"]:  # før tid: kun hvis grænsen også er nået lige nu, for tallene kan være gamle, eller et tidligere forsøg kan have trukket ud
            hit = left.get("full", False)
            with contextlib.suppress(Exception):
                hit = hit if claude else await asyncio.wait_for(_at_limit(account, True), READ_S)
            if not hit:
                _change(account, pid, state="waiting", why="", next=0, tries=0, calling=False)
                return
        mine = next((c for c in left["rows"] or [] if c.get("id") == p["credit"]), {})
        if not mine.get("usable", True):  # Claude siger på forhånd, at den ikke kan bruges lige nu
            return await _again(account, p, "nothing")
        p = _change(account, pid, doubt=True, count=mine["left"] if claude else left["count"])
        if not p:
            return
        try:
            answer = await claude_reset.use(account, p["credit"], p["key"], p["count"]) if claude else (await asyncio.to_thread(_codex, account, "account/rateLimitResetCredit/consume", {"idempotencyKey": p["key"], "creditId": p["credit"]}, USE_S)).get("outcome")
        except Exception as exc:
            return await _again(account, p, "silent", exc)
        if answer == "nothingToReset":
            # Intet blev brugt. Claude får en ny nøgle næste gang, så det gamle nej ikke bare gentages
            p = _change(account, pid, doubt=False, **({"key": _key(account, p["key"])} if claude else {}))
            return await _again(account, p, "nothing") if p else None
        if answer == "noCredit":
            _change(account, pid, state="failed", why="none", done=int(_now()), calling=False)
            return await _tell(account, p, f"{_name(account)} siger, at der ikke er en nulstilling at bruge. Se selv efter her: {{link}}",
                               f"{_name(account)} says there is no reset to use. Check for yourself here: {{link}}")
        if answer not in ("reset", "alreadyRedeemed"):
            return await _again(account, p, "silent", answer)
    if _change(account, pid, state="used", why="", done=int(_now()), calling=False):
        usage_manager.forget()
        await _tell(account, p, "Din gemte nulstilling er brugt, så der er plads igen.", "Your banked reset has been used, so there is room again.")


def _next_try(p: dict[str, Any]) -> float | None:
    """Hvornår der prøves igen. None: ikke flere forsøg."""
    now, tries = _now(), p["tries"]
    if tries > len(WAITS):
        return None
    at = now + WAITS[tries - 1]
    if p["expires"]:
        at = min(at, p["expires"] - LAST)
    return at if at >= now + 10 else None


async def _again(account: str, p: dict[str, Any], why: str, exc: Any = None) -> None:
    """Et forsøg gik ikke. Prøv igen om lidt, eller giv op og sig det."""
    if exc:
        print(f"[AI-CLI-Hub] Nulstillingen kunne ikke bruges ({p['tries']}. forsøg): {exc!r}", flush=True)
    now, at = _now(), None if p.get("now") and why == "nothing" else _next_try(p)  # den, der selv trykker, får svaret med det samme
    if now < p["at"] and (not p["doubt"] or not at):  # det var før tid, fordi grænsen var nået. Planen gælder stadig
        _change(account, p["id"], state="waiting", why="", next=now + LIMIT_AGAIN, tries=0, calling=False)
        return
    tell = not at or (p["tries"] >= 2 and not p["told"])  # én gang undervejs, og altid når hubben giver op
    p = _change(account, p["id"], why=why, calling=False, told=p["told"] or tell, **({"state": "trying", "next": at} if at else {"state": "failed", "done": int(now)}))
    if not p or not tell:
        return
    more = ("Hubben prøver igen. ", "The hub will try again. ") if at else ("Hubben prøver ikke mere. ", "The hub won't try again. ")
    if why == "nothing":
        await _tell(account, p, f"Der er ikke noget at nulstille lige nu. {more[0]}{{end}}Se den her: {{link}}", f"There is nothing to reset right now. {more[1]}{{end}}See it here: {{link}}")
    else:
        await _tell(account, p, f"Nulstillingen kunne ikke bruges. {more[0]}{{end}}Brug den selv her: {{link}}", f"The reset couldn't be used. {more[1]}{{end}}Use it yourself here: {{link}}")


# --- Kald fra siden ---

class PlanBody(BaseModel):
    at: int = 0
    now: bool = False  # brug den med det samme
    early: bool = False
    uses: bool  # det, ejeren fik at vide og sagde ja til
    credit: str = ""
    left: int | None = None  # hvor mange der var, da der blev sagt ja
    confirm: bool = False


def _owner(request: Request, user: str = Depends(auth.get_current_user)) -> str:
    if guests.current(request) or user == "guest" or request.headers.get("x-ai-hub-browser") or not auth._own_page(request.headers):
        raise HTTPException(status_code=403, detail="Kun hubbens ejer kan planlægge en nulstilling.")
    return user


def _account(account: str) -> str:
    account = accounts.key(account)
    acc = accounts.get(account)
    if not acc or acc.get("removed") or not _link(account):
        raise HTTPException(status_code=404, detail="Kontoen findes ikke.")
    return account


@router.get("/api/reset-plan/{account}")
async def api_plan(account: str, now: bool = False, _user: str = Depends(_owner)):
    """Det, arket skal bruge: hvilken nulstilling det gælder, og et forslag til tidspunkt."""
    at_once, found, now = now, await _found(_account(account)), _now()
    end = found["expires"]
    if not at_once and end and end - now < MARGIN + 180:
        raise HTTPException(status_code=409, detail="Nulstillingen udløber om få minutter, så den kan ikke nå at blive planlagt. Brug den selv nu.")
    # Er der ikke et kvarter igen, foreslås midt i den tid, der er
    suggest = end and (end - BEFORE if end - BEFORE >= now + 60 else (now + end - MARGIN) / 2)
    return {**found, "suggest": suggest and int(suggest), "latest": end and end - MARGIN,
            "phone": push.has_phones()}


@router.post("/api/reset-plan/{account}")
async def api_plan_save(account: str, body: PlanBody, _user: str = Depends(_owner)):
    account = _account(account)
    if not body.confirm:
        raise HTTPException(status_code=400, detail="Planen er ikke bekræftet.")
    found = await _found(account)
    if found["uses"] != body.uses or (found["uses"] and found["credit"] != body.credit):
        raise HTTPException(status_code=409, detail="Nulstillingen har ændret sig, siden du åbnede. Luk, og prøv igen.")
    if found.get("left") and body.left != found["left"]:  # ellers kunne det samme ja bruge en til
        raise HTTPException(status_code=409, detail="Nulstillingen har ændret sig, siden du åbnede. Luk, og prøv igen.")
    at = int(_now()) if body.now else body.at
    if body.now and not found["uses"]:
        raise HTTPException(status_code=409, detail="Nulstillingen har ændret sig, siden du åbnede. Luk, og prøv igen.")
    if not body.now and at <= _now():
        raise HTTPException(status_code=400, detail="Tidspunktet er allerede passeret. Vælg et senere.")
    if not body.now and found["expires"] and at > found["expires"] - MARGIN:
        raise HTTPException(status_code=400, detail="Vælg et tidspunkt mindst 2 minutter før, den udløber.")
    left = found.pop("left", None) or 0
    found.pop("label", None)
    with _edit() as plans:
        old = _plans(plans).get(account) or {}
        if old and _in_call(old):
            raise HTTPException(status_code=409, detail="Nulstillingen er ved at blive brugt lige nu.")
        # Mangler der svar på et forsøg med den samme nulstilling, skal den nye plan også vide det
        same = found["uses"] and old.get("credit") == found["credit"]
        doubt = bool(same and old.get("doubt") and old["state"] != "used")
        went = doubt and left and old.get("count", 0) > left
        if went:  # det gamle forsøg gik igennem uden at svare. Ejeren skal selv sige ja til en til
            plans[account] = {**old, "state": "used", "why": "", "done": int(_now()), "calling": False}
    if went:
        raise HTTPException(status_code=409, detail=f"Den forrige nulstilling gik igennem. Der er {left} tilbage.")
    with _edit() as plans:
        plans[account] = {
            "id": secrets.token_hex(4), "at": at, "now": body.now, **found, "early": body.early and found["uses"] and not body.now,
            "key": old["key"] if doubt or (same and left and old.get("count") == left and old["key"]) else _key(account, f"{found['credit']}/{left}" if left else found["credit"]) if found["uses"] else "", "state": "waiting", "why": "", "next": 0, "tries": 0,
            "calling": False, "told": False, "doubt": doubt, "count": old.get("count", 0) if same else left, "done": None,
        }
    _looked.pop(account, None)
    if body.now:
        await tick()  # så den ikke venter på planlæggeren
    return {"ok": True}


@router.delete("/api/reset-plan/{account}")
def api_plan_remove(account: str, _user: str = Depends(_owner)):
    account = accounts.key(account)
    with _edit() as plans:
        if (old := _plans(plans).get(account)) and _in_call(old):
            raise HTTPException(status_code=409, detail="Nulstillingen er ved at blive brugt lige nu.")
        plans.pop(account, None)
    return {"ok": True}
