"""Hvornår er det værd at korte en samtale ned? Ren regning på de tal, agenterne selv har meldt. Der spørges aldrig en model.

Et svar er sjældent ét kald: agenten læser hele samtalen igen for hvert trin. En nedkortning koster et resumé og en ny indlæsning,
og bagefter er samtalen ikke tom, for agentens egne regler og værktøjer fylder stadig. Der foreslås kun noget, når prisen er tjent
hjem på HOME kald, cirka to beskeder. Tallene er målt på rigtige samtaler."""
from __future__ import annotations

import re
from typing import Any, NamedTuple

from app import accounts, branch, spoerg

HOME = 20
SUMMARY = 8_000  # så meget skrives der i et resumé
GROWTH, REPLY = 2_400, 900  # nyt at læse og skrive pr. kald
DONE = "Samtalen er kortet ned."
LEAST = 20_000  # kan der spares mindre, er det ikke besværet værd
BASE_MOST = 60_000  # begynder samtalen større end det, er det ikke agentens egne regler, der fylder


class Price(NamedTuple):
    """I forhold til prisen på almindelig ny læsning."""
    again: float  # læse det, der huskes i forvejen
    new: float  # læse noget nyt og huske det
    write: float
    cold: float  # læse det hele forfra for at korte det ned
    keeps: int  # så mange sekunder huskes det
    base: int  # så meget fylder samtalen efter en nedkortning, når det ikke er målt
    fresh: float  # så stor en del af det skal læses som nyt


PRICES = {
    "claude": Price(.05, 2, 5, 1.25, 3600, 87_000, .6),
    "claude-old": Price(.10, 2, 5, 1.25, 3600, 87_000, .6),
    "fable": Price(.025, 2, 5, 1.25, 3600, 87_000, .6),
    "codex": Price(.05, 1, 5, 1, 1800, 45_000, 1),
    "codex-old": Price(.10, 1, 5, 1, 1800, 45_000, 1),
}


def _price(provider: str, model: str) -> Price | None:
    if accounts.is_claude(provider):
        return PRICES["fable" if re.search(r"fable-5-[12]", model) else "claude" if not model or re.search(r"(opus|sonnet)-5-[56]", model) else "claude-old"]
    if accounts.is_codex(provider):
        return PRICES["codex-old" if re.search(r"gpt-(5|6(?!\.[1-9]))", model) else "codex"]
    return None  # Gemini og egne modeller


def advice(price: Price, used: int, *, limit: int = 0, pause: float = 0, switched: bool = False, start: int = 0, rest: int = 0, keeps: int = 0, no: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """why er grunden, og less er, hvor mange procent mindre hvert svar bruger bagefter. 0, når det ikke er målt.

    limit: her korter agenten selv ned. start: læst i det første kald. rest: læst i det første kald efter seneste nedkortning."""
    base = rest or (max(30_000, start + 20_000) if start else price.base)
    if used < base + LEAST:
        return None
    cold = switched or pause >= (keeps or price.keeps)
    cost = (price.cold if cold else price.again) * used + price.write * SUMMARY + price.new * base * (1 if cold else price.fresh) + price.again * base
    otherwise = (price.new if cold else price.again) * used
    saved = price.again * (used - base)
    soon = bool(limit) and used >= .9 * limit
    if not soon and cost - otherwise > HOME * saved:
        return None
    if no:
        if soon:
            if no["why"] == "soon":
                return None
        elif no["times"] >= 2 or not (used >= 1.25 * no["used"] or (cold and no["why"] not in ("pause", "model"))):
            return None
    less = int(100 * saved / (price.again * used + price.new * GROWTH + price.write * REPLY) // 5 * 5) if start or rest else 0
    return {"why": "soon" if soon else "model" if switched else "pause" if cold else "long", "less": less}


def words(why: str, less: int) -> tuple[str, str]:
    then = f"hvert svar bruger ca. {less} % mindre" if less else "de næste svar bruger mindre"
    keep = f"Kort den ned? Det vigtigste bliver husket, og {then}."
    return {
        "long": ("Samtalen er blevet lang", keep),
        "pause": ("Kort samtalen ned først?", f"Efter pausen skal alt læses forfra. Kortes det ned nu, bliver det vigtigste husket, og {then}."),
        "model": ("Kort samtalen ned først?", f"Den nye model skal læse alt forfra. Kortes det ned nu, bliver det vigtigste husket, og {then}."),
        "soon": ("Samtalen er næsten fuld", "Den bliver snart kortet ned af sig selv. Gør det nu, mens der er ro."),
        "full": ("Samtalen er næsten fuld", "Kort den ned, så modellen kan blive ved med at huske det vigtigste."),
    }[why]


def _context(m: dict[str, Any]) -> dict[str, Any]:
    return (m.get("usage") or {}).get("context") or {}


def _limit(provider: str, used: int, size: int) -> int:
    """Her korter agenten selv ned. Målt: Claude ved ca. 367.000, også når den melder plads til 1 mio. En enkelt gang først ved kanten."""
    if accounts.is_codex(provider):
        return int(size * .95)
    early = min(size, 400_000) - 33_000
    return max(0, early if used < early else size - 33_000)


def for_chat(chat: dict[str, Any], now: float) -> dict[str, Any] | None:
    """Forslaget til samtalen, som den ligger nu, eller ingenting. Den, der kalder, ved, om der er noget i gang."""
    view = branch.visible(chat)
    last = view[-1] if view else {}
    if last.get("role") != "assistant" or any(last.get(k) for k in ("failed", "stopped", "interrupted", "compact_noop", "aside")):
        return None
    if any(chat.get(k) for k in ("guest", "panel_of", "part_of", "sync_hidden", "deleted", "queue", "behind", "resume")):
        return None
    if str(last.get("model") or "").startswith("<"):
        return None  # Claudes egen besked om, at grænsen er nået, er ikke et svar
    said = str(last.get("content") or "").rstrip()
    if said.endswith("?") or spoerg.in_text(said):
        return None  # midt i noget
    surface, auto = chat.get("surface") or "agent", chat.get("provider") == "auto"
    provider = str(last.get("provider") if auto else chat.get("provider") or "")

    def mine(m: dict[str, Any]) -> bool:
        return m.get("role") == "assistant" and m.get("provider") == provider and (m.get("surface") or surface) == surface and not m.get("aside")

    if not mine(last):
        return None
    local = provider == "ollama"
    if not (local and surface == "chat"):  # begynder agenten alligevel forfra, er der intet at spare
        sid, afresh = branch.session(chat, view, provider, surface, (chat.get("chat_sessions" if surface == "chat" else "provider_sessions") or {}).get(provider), False)
        if afresh or not sid:
            return None

    shortened = chat.get("compact") or {}
    start = rest = used = size = 0
    cut = shortened.get("at") or 0  # hvornår den sidst blev kortet ned
    ground, sid = "start", ""  # hvad det næste første kald viser
    for m in view:
        c = _context(m)
        if mine(m) and c.get("used"):
            if m.get("sid") and sid and m["sid"] != sid:
                ground = "start"
            sid = m.get("sid") or sid
            first = int(c.get("first") or 0)
            if c.get("shrunk") or ground == "rest":
                rest = first
                cut = max(cut, m.get("created_at") or 0) if c.get("shrunk") else cut
            elif ground:
                start, rest = first if first <= BASE_MOST else 0, 0
            ground, used, size = "", int(c["used"]), int(c.get("size") or 0) or size
        if m.get("compact_boundary") or m.get("id") == shortened.get("after_id"):
            cut = max(cut, m.get("created_at") or 0)
            start = rest = used = 0
            ground = "rest" if m.get("compact_boundary") or shortened.get("summary") else "start"
    if not used:
        return None
    no = chat.get("compact_no")
    if no and (cut > no["at"] or used < .7 * no["used"]):
        no = None  # samtalen er blevet kortet ned siden, så det nej gælder ikke mere

    if local:  # koster ikke noget, så her tæller kun pladsen
        filled = _context(last).get("filled") or (100 * used / size if size else 0)
        found = {"why": "full", "less": 0} if filled >= 80 and not no else None
    else:
        was, model = (re.sub(r"\[.*|-\d{8}$", "", str(x or "")) for x in (last.get("model"), "" if auto else chat.get("model")))
        price = _price(provider, model or was)
        written = (last.get("usage") or {}).get("cache_creation") or {}
        found = price and advice(
            price, used, limit=_limit(provider, used, size) if size else 0, pause=now - float(last.get("created_at") or now),
            switched=bool(model and was and model != was), start=start, rest=rest,
            keeps=300 if written.get("ephemeral_5m_input_tokens") and not written.get("ephemeral_1h_input_tokens") else 0, no=no,
        )
    if not found:
        return None
    title, text = words(**found)
    return {"why": found["why"], "used": used, "title": title, "text": text, "times": no["times"] if no else 0}


def refused(chat: dict[str, Any], now: float) -> dict[str, Any] | None:
    """Det, der gemmes på samtalen, når brugeren siger nej. Så gælder det på alle enheder."""
    tip = for_chat(chat, now)
    return {"times": tip["times"] + 1, "used": tip["used"], "why": tip["why"], "at": int(now)} if tip else None


def lighter(messages: list[dict[str, Any]], answer: dict[str, Any]) -> tuple[dict[str, Any], int] | None:
    """Det første svar efter en nedkortning viser, hvor meget den hjalp: linjen om nedkortningen og procenten."""
    first, same = int(_context(answer).get("first") or 0), []
    for m in messages:
        if m.get("id") == answer.get("id"):
            break
        if m.get("role") == "assistant" and not m.get("aside"):
            same.append(m)
    if not first or not same or same[-1].get("content") != DONE:
        return None
    before = next((m for m in reversed(same[:-1]) if _context(m).get("used")), {})
    if (before.get("provider"), before.get("surface") or answer.get("surface")) != (answer.get("provider"), answer.get("surface")):
        return None
    less = round(100 * (1 - first / _context(before)["used"]))
    return (same[-1], less) if less >= 5 else None
