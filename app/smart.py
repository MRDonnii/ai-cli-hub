"""Smart: tre trin (small, mid, big) efter opgavens tyngde, og hvornår en model har givet op.

Reglerne:
- Tre trin: en lille model til det lette (small), en mellemmodel som Sonnet til det meste (mid), og en stor som Opus til det svære (big).
- Når en mindre model selv siger, at den ikke fandt det (MARK eller GAVE_UP), eller når brugeren viser, at svaret ikke løste det
  (UNHAPPY, det samme spørgsmål igen, den samme fil igen, Prøv igen), går opgaven ét trin op (small -> mid -> big).
- Opgaven bliver på sit trin, så længe brugeren fortsætter på den samme opgave, til brugeren siger tak eller skifter emne (moved_on).
- Hubben prøver højst én gang mere af sig selv for hver besked, og kun når brugeren har valgt Smart.

Her er kun rene funktioner. chat_manager.py vælger kontoen, og resume.py sætter det næste forsøg i gang.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

Row = dict[str, Any]
FULL = 95  # procent brugt. Så er der ikke plads til en opgave (det samme som i advisor.py)
LEVELS = ("small", "mid", "big", "top")  # top: Claude Opus, kun når en opgave sidder fast på big
_RANK = {e: i for i, e in enumerate(("", "low", "medium", "high", "xhigh", "max"))}

# --- Mærket, den lille model slutter med ---
# Den skal vælge mellem to hver gang. Skulle den kun skrive noget, når den gav op, glemte den rigtige Haiku det.
# En henvisning, som Markdown aldrig viser, så den heller ikke ses i Claude-appen.
MARK = "[hubben]: #videre"  # den gav op
DONE = "[hubben]: #klaret"
_WANT = MARK.replace(" ", "")
_ENDS = (_WANT, DONE.replace(" ", ""), "#videre", "#klaret")  # Haiku glemmer nogle gange det forreste
_DECOR = r"[ \t`*_]*"
_MARK = rf"(?:{_DECOR}\[hubben\]:?[ \t]*<?|(?:(?<=\n)|\A){_DECOR})#(?:videre|klaret)>?[ \t`*_.]*"
_LINE = re.compile(rf"{_MARK}(?=\n)", re.I)
_ANY = re.compile(rf"{_MARK}(?=\n|\Z)", re.I)
_TAIL = re.compile(rf"(?:(?:(?<=\n)|\A){_DECOR}#[a-z]{{0,6}}[ \t`*_.]*|{_DECOR}(?:\[[^\n\[]{{0,60}})?)\Z", re.I)
_PLAIN_TAIL = re.compile(rf"{_DECOR}\Z")
_EMPTY_FENCE = re.compile(r"\s*```\w*\s*```\s*\Z")

ASK = (
    "Svaret bliver vurderet af et program. Den allersidste linje i ethvert svar SKAL være præcis en af disse to, for sig selv efter en tom linje:\n"
    f"{DONE}\n{MARK}\n"
    "Skriv #klaret, når opgaven er løst, når spørgsmålet er besvaret med sikkerhed (også et sikkert nej), eller når du kun venter på et login, en tilladelse eller et valg fra brugeren.\n"
    "Skriv #videre, når du ikke fandt det, brugeren bad om, når svaret er et gæt, eller når du ville bede brugeren om flere oplysninger for at finde årsagen. Så tager en større model over.\n"
    "Brugeren ser ikke linjen, så nævn den aldrig. Et svar uden linjen er ugyldigt."
)
AGAIN = (
    "En mindre model har svaret i den her samtale, og det løste ikke opgaven. Du er en større model og tager over nu. Undersøg det selv fra bunden, "
    "og gentag ikke de tidligere gæt. Det, der allerede er gjort (filer, kommandoer, systemer), står der stadig, så se efter, og gør ikke noget to gange."
)


def _norm(text: str) -> str:
    return re.sub(r"[ \t`*_<>.]", "", text).lower()


class Filter:
    """Fjerner mærket, mens svaret skrives, også når det kommer i flere bidder."""

    def __init__(self) -> None:
        self.held = ""  # kan være begyndelsen på mærket
        self.seen = False  # den gav op
        self.cut = False  # der er taget et mærke ud

    def _note(self, found: re.Match[str]) -> str:
        self.cut = True
        self.seen = self.seen or "#videre" in found[0].lower()
        return ""

    def feed(self, text: str) -> str:
        """Det, der må vises nu."""
        text = _LINE.sub(self._note, self.held + text)
        found = _TAIL.search(text, max(0, len(text) - 200))
        if found and re.search(r"[\[#]", found[0]) and not any(w.startswith(_norm(found[0])) for w in _ENDS):
            found = _PLAIN_TAIL.search(text, max(0, len(text) - 200))
        at = found.start() if found else len(text)
        self.held = text[at:]
        return text[:at]

    def rest(self) -> str:
        """Teksten er slut her. Et halvt mærke skal heller ikke ses."""
        text, self.held = self.held, ""
        norm = _norm(text)
        self.seen = self.seen or norm in (_WANT, "#videre")
        if not norm.startswith("[hub") and norm not in _ENDS:
            return text
        self.cut = True
        return ""


def without(text: str) -> str:
    """En hel tekst uden mærket."""
    clean, n = _ANY.subn("", text)
    return tidy(clean) if n else text


def thought(text: str) -> str:
    """Modellens tanker. Dér kan den også nævne mærket midt i en sætning."""
    return re.sub(_MARK, " ", text, flags=re.I)


def tidy(text: str) -> str:
    """Stod mærket i en kodeblok, er den tom nu."""
    return _EMPTY_FENCE.sub("", text).rstrip()


# --- Hvad der står i beskederne ---

HARD = re.compile(
    r"arkitektur|architect|sikkerhed(?:shul\w*)?|\bsecurity\b|vulnerab\w*|krypter\w*"
    r"|race.?condition|deadlock|hukommelseslæk|memory\s*leak|(?:går|falder|vælter)\s+ned|\bcrash\w*"
    r"|(?:hele|alt\s+i)\s+(?:projekt\w*|kode\w*|app\w*|system\w*)|samtlige\s+\w+|\balle\s+(?:vores\s+)?\d+\s+\w+"
    r"|\bhel[te]?\s+ny\w*\b|fra\s+bunden|(?:dyb|grundig|svær)\w*\s+fejlfinding", re.I)
MID = re.compile(
    r"finde?\s*n?\s*ud\s*af|hvorfor|undersøg|(?:virker|fungerer)\s(?:\w+\s){0,2}ikke|fejl|refactor\w*|debug\w*|\bbyg\w*|implement\w*"
    r"|\bwhy\b|figure (?:it )?out|find out|investigat\w*|(?:does|do|did)(?:n.?t| not) work|not working|\bbugs?\b|\berrors?\b|\bbuild\w*"
    r"|\b(?:ret|rette|retter|tilføj|opret|ændr|opdater|opdatér|omskriv|gennemgå|analyser|analysér)\w*"
    r"|\blav\s+(?:en|et)\s+(?:ny\w*\s+)?(?:side|knap|kort|funktion|fil|script|program|oversigt|tabel|graf|formular|prøve|test|modul|komponent)\b"
    r"|\bskriv\s+(?:en|et|kode|script|prøve|test|funktion)\b"
    r"|\b(?:fix|create|update|rewrite|review|analyz)\w*|\badd\s+(?:a|an|the|support|new|button|page|test|feature)\b"
    r"|```|\b[\w./-]+\.(?:py|js|ts|tsx|jsx|html|css|json|ya?ml|md|sh|sql|rs|go|toml)\b", re.I)
UNHAPPY = re.compile(
    r"(?:virker|fungerer|duer|hjalp|hjælper|passer|lykkedes)\s(?:\w+\s){0,2}ikke|\bstadig(?:væk)?\b|prøv\s(?:\w+\s)?igen|en gang til|finde?\s*n?\s*ud\s*af"
    r"|(?:kig|se|led|søg)\s(?:\w+\s){0,2}igen|\bforkert\b|tager fejl|ikke (?:rigtigt|korrekt|løst|godt nok|det, jeg|det jeg)|^jamen\b"
    r"|(?:does|do|did)(?:n.?t| not) (?:work|help)|not (?:working|right|fixed|correct|it\b|good enough)|\bstill\b|try (?:it )?again|look again|\bwrong\b|figure (?:it )?out", re.I)
_NO = re.compile(r"(?:nej|nope?|næ)\b(?!\s*,?\s*(?:tak|det er fint|det behøves|thanks|thank you))", re.I)
_REFERS = re.compile(
    r"^(?:og|men|så|det|der|den|de|ja|nej|jamen|okay|ok|hvad med|and|but|so|yes|no|it|what about)\b"
    r"|\b(?:den|dem|denne|dette|disse|deri|derfra|også|stadig|igen|samme|that|this|these|those|them|also|still|again|same)\b", re.I)
_PRAISE = set("tak perfekt super fedt genialt virker dejligt herligt skønt sejt thanks thank great perfect works awesome".split())
_KIND = _PRAISE | set("mange tusind det den var er nu så for hjælpen hjælp godt fint ok okay flot bare ja you it now the help that very much nice cool so".split())
_COMMON = set(
    "hvad hvor hvordan hvorfor hvornår hvem hvilken hvilke hvilket skal ville kunne skulle have havde være været blev bliver eller ikke også efter inden under over mellem "
    "noget nogen nogle alle dine mine deres vores mange meget mere mest lige bare gerne igen sige siger lave laver lavet gøre gjort kommer finde finder kigge hjælp hjælpe "
    "vise viser bruge bruger dette disse derfor fordi altså først sidst denne måske godt helt sådan samme andre andet anden både hver "
    "they them what when where which that this with from your have does should would could about there their make show find help please want need some more just like".split())

_GAVE_UP = re.compile(
    r"\bjeg (?:kan|kunne|har|fik)(?: \w+){0,3}? ikke(?: \w+){0,3}? (?:finde|fundet|se|set|afgøre|afgjort|genkende|identificere|bestemme|forklare|løse|løst|svare|vurdere|gætte|regne ud|sige)\b"
    r"|\b(?:kan|kunne) jeg (?:\w+ ){0,2}ikke (?:\w+ ){0,2}(?:finde|se|afgøre|genkende|identificere|bestemme|forklare|løse|svare|vurdere|sige)\b"
    r"|\bjeg fandt (?:den |det |dem )?(?:ikke|ingen|intet)\b|\bjeg ved (?:\w+ )?ikke\b|\bved jeg (?:\w+ )?ikke\b|\bjeg er (?:\w+ )?(?:ikke|usikker) (?:helt )?(?:sikker|på)\b"
    r"|\blykkedes (?:det |mig )*ikke\b|\bjeg er i tvivl\b"
    r"|\bI (?:can.?t|cannot|can not|could ?n.?t|could not|was ?n.?t able to|was not able to|am unable to|was unable to|am not able to|have ?n.?t been able to)(?: \w+){0,3}? "
    r"(?:find|see|tell|determine|identify|figure|locate|explain|solve|reproduce|work out|say)\b|\bI(?:.m| am) not (?:\w+ )?(?:sure|certain)\b|\bI (?:do not|don.?t) know\b|\bI did(?:n.?t| not) find\b", re.I)
_SOLVED = re.compile(
    r"\b(?:men|så|derfor|i stedet)\b[^.\n]{0,60}\b(?:jeg|har|fandt|lavede|brugte|rettede|fik|løste|virker)\b[^.\n]{0,40}\b(?:rettet|lavet|løst|fundet|brugt|brugte|lavede|rettede|løste|fandt|virker)\b"
    r"|\b(?:but|so|instead)\b[^.\n]{0,40}\bI(?:.ve| have)? (?:found|fixed|made|used|created|added|solved)\b", re.I)
_NEEDS = re.compile(
    r"log(?:ge)? (?:\w+ )?ind\b|\blogin\b|\blogget ind\b|adgangskode|kodeord|password|tilladelse|\blov til\b|godkend|\bgive? (?:mig )?adgang|api.?nøgle|\btoken\b"
    r"|permission|sign in|log in|logged in|credential|api.?key|grant (?:me )?access"
    r"|\bhvilke[nt]? (?:af )?[^.?\n]{0,60}(?:vil|ønsker|mener|foretrækker) du|\bvil du (?:hellere )?have\b|which [^.?\n]{0,60}(?:do|would) you", re.I)
_SEND = re.compile(r"(?:vedhæft|upload|send|del|attach|share)\w*[^.\n]{0,40}(?:billede|skærmbillede|fil|log|image|screenshot|picture|file)", re.I)
_YOU = re.compile(r"\b(?:du|dig|din|dit|dine|you|your)\b", re.I)
_YES_NO = re.compile(r"^\W*(?:er der|er det|er den|har (?:jeg|vi|du|den|det)|findes|ligger der|står der|kan (?:jeg|man|den|det)|må (?:jeg|man)|is there|are there|is (?:it|the)|do (?:i|we|you)|does|have (?:i|we)|can i)\b", re.I)
_LIMIT = re.compile(r"usage limit|rate.?limit|\bquota\b|hit your .{0,20}limit|too many requests|\b(?:429|503|529)\b|overloaded|⚠️|API Error", re.I)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _key_words(text: str) -> set[str]:
    return {w for w in _words(text) if len(w) > 3 and w not in _COMMON}


def _shares(a: set[str], b: set[str]) -> bool:
    """Et fælles ord, også når det er bøjet: boks og boksen."""
    return any(x.startswith(y) or y.startswith(x) for x in a for y in b)


def up(lvl: str) -> str:
    """Ét trin op: small -> mid -> big -> top."""
    return {"small": "mid", "mid": "big", "big": "top"}.get(lvl, lvl)


def top(a: str, b: str) -> str:
    """Det højeste af to trin."""
    ia = LEVELS.index(a) if a in LEVELS else 0
    ib = LEVELS.index(b) if b in LEVELS else 0
    return LEVELS[max(ia, ib)]


def hard(text: str, files: list[Row] | None = None) -> bool:
    """Skal begynde direkte på den store model (big)."""
    return len(text) > 500 or bool(HARD.search(text))


def level(text: str, files: list[Row] | None = None) -> str:
    """Hvilket trin en ny besked begynder på: small til det lette, mid til det meste, big til det svære."""
    if hard(text, files):
        return "big"
    if len(text) > 140 or bool(MID.search(text)) or any(f.get("is_image") for f in files or ()):
        return "mid"
    return "small"


def asks(answer: str) -> bool:
    """Svaret slutter med et spørgsmål til brugeren. Så er et nej bare et svar."""
    return "```spoerg" in answer or answer.rstrip(" *_`\n").endswith("?")


def unhappy(text: str, answer: str = "") -> bool:
    """Brugeren viser, at det seneste svar ikke løste det."""
    text = text.strip()
    if len(_words(text)) > 60:
        return False
    return bool(UNHAPPY.search(text)) or (bool(_NO.match(text)) and len(_words(text)) <= 15 and not asks(answer))


def repeated(text: str, files: list[Row] | None, before: list[Row]) -> bool:
    """Det samme spørgsmål eller den samme fil en gang til."""
    new = set(_words(text))
    sent = {(f.get("name"), f.get("size")) for f in files or ()}
    for m in before:
        old = set(_words(str(m.get("content") or "")))
        if len(new) > 1 and len(new & old) >= .75 * len(new | old):
            return True
        if sent & {(f.get("name"), f.get("size")) for f in m.get("attachments") or ()}:
            return True
    return False


def thanks(text: str) -> bool:
    words = set(_words(text))
    return bool(words & _PRAISE) and words <= _KIND


def moved_on(text: str, task: list[Row]) -> bool:
    """Brugeren er gået videre til noget andet end det, beskederne i task handler om."""
    last = str(task[-1].get("content") or "") if task else ""
    if thanks(text) and not asks(last):
        return True
    words = _words(text)
    if _REFERS.search(text.strip()) or not _key_words(text) or (len(words) < 4 and not text.rstrip().endswith("?")):
        return False
    said = " ".join(str(m.get("content") or "")[:3000] for m in task)
    return not _shares(_key_words(text), _key_words(said))


def choose(text: str, files: list[Row] | None, view: list[Row], state: Row | None, retry: bool = False) -> Row:
    """Hvor stor en model den næste besked skal have. view er samtalen indtil nu, og state er det, der blev husket sidst.

    level: "small", "mid" eller "big". again: et tidligere svar løste det ikke, og det skal den større have at vide. of: beskeden, opgaven begyndte med. Tom, når den begynder nu.
    """
    state = state or {}
    was = str(state.get("level")) if state.get("level") in LEVELS else "small"
    own = level(text, files)
    start = next((i for i, m in enumerate(view) if m.get("id") == state.get("of")), None)
    if start is None:  # ikke husket: de seneste beskeder
        start = next((i for i in range(max(0, len(view) - 4), len(view)) if view[i].get("role") == "user"), len(view))
    task = view[start:]
    last = next((m for m in reversed(task) if m.get("role") == "assistant"), None)
    if retry and last and last.get("failed"):  # det gik galt af en anden grund, så det er den samme, der prøver igen
        return {"level": top(was, own), "again": False, "of": str(state.get("of") or "")}
    of = str(task[0].get("id") or "") if task else ""
    if last and not last.get("failed") and not last.get("stopped"):
        failed = retry or unhappy(text, str(last.get("content") or "")) or repeated(text, files, [m for m in task if m.get("role") == "user"])
        if failed:
            return {"level": top(up(was), own), "again": was != "top", "of": of}
    if last and not moved_on(text, task):
        kept = up(was) if state.get("failed") else was
        return {"level": top(kept, own), "again": bool(state.get("failed")), "of": of}
    return {"level": own, "again": False, "of": ""}


def gave_up(question: str, answer: str, marked: bool, files: bool = False, edited: bool = False) -> bool:
    """Den lille model fandt ikke ud af det. marked: den skrev mærket. edited: den har rettet i filer, så den har nok løst noget."""
    text = re.sub(r"```.*?(?:```|\Z)|^>.*$", " ", answer, flags=re.S | re.M).strip()
    if "```spoerg" in answer or (len(text) < 400 and _LIMIT.search(text)):
        return False
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text[-900:])
    if any(_YOU.search(s) and (_NEEDS.search(s) or (not files and _SEND.search(s))) for s in sentences):
        return False  # det kan en større model heller ikke komme videre uden
    if marked:
        return True
    if edited or re.match(r"\W*(?:nej|no)\b", text, re.I) or _YES_NO.match(question):
        return False  # et ærligt nej er også et svar
    part = text if len(text) <= 900 else text[-300:]
    found = _GAVE_UP.search(part)
    return bool(found) and not _SOLVED.search(part[found.start():])


# --- Hvem der skal prøve ---

def model(entry: Row, part: str) -> str | None:
    """Den nyeste model i en familie, ellers kontoens egen. Aldrig Fable: den er for dyr til at blive valgt af sig selv. None, når der ikke er andre."""
    ids = [m["id"] for m in entry.get("models") or () if "fable" not in m["id"].lower()]
    if part and (hit := next((i for i in ids if part in i), None)):
        return hit
    own = str(entry.get("default_model") or "")
    return own if "fable" not in own.lower() else ids[0] if ids else None


def pick(
    rows: list[Row],
    room: Callable[[Row], float],
    first: str = "",
    busy: Callable[[Row], int] | None = None,
) -> Row | None:
    """Den med mest plads, men helst den konto, der har samtalen (first). En, der er brugt op, vælges ikke.
    Når flere opgaver kører samtidig (busy > 0), spredes nye opgaver ud på de øvrige ledige agenter. room er -1, når det ikke vides."""
    free = [r for r in rows if not 0 <= room(r) <= 100 - FULL]

    def score(r: Row) -> tuple[bool, float]:
        left = room(r)
        load = busy(r) if busy and r["provider"] != first else 0
        eff = (left if left >= 0 else 0.0) - 15.0 * load if load else left
        return (r["provider"] == first, eff)

    return max(free, key=score, default=None)


def bigger(rows: list[Row], now: Row) -> list[Row]:
    """Dem på næste trin, der er en anden model eller tænker mere grundigt end den, der lige har prøvet."""
    return [
        r for r in rows
        if (r["provider"], r["model"]) != (now["provider"], now["model"])
        or _RANK.get(r["effort"], 0) > _RANK.get(now["effort"], 0)
    ]


# --- Det, der bliver sagt ---

def name(mid: str, label: str = "") -> str:
    """Modellens korte navn: Haiku, Sonnet, Opus, Orchestrator (Opus)."""
    if "orchestrator" in mid.lower():
        return label or "Orchestrator"
    if found := re.search(r"haiku|sonnet|opus|fable", mid, re.I):
        return found[0].capitalize()
    return re.sub(r"\s*\(.*\)$", "", label or mid) or "Den lille model"


def line(small: str, big: str = "", full: bool = False) -> str:
    """Linjen mellem de to forsøg. Den oversættes på siden (en.json)."""
    if big:
        return f"{small} fandt det ikke, så {big} prøver nu" if big != small else f"{small} fandt det ikke og prøver nu mere grundigt"
    return f"{small} fandt det ikke, og de større modeller har ikke mere forbrug lige nu" if full else f"{small} fandt det ikke, og der er ingen større model at prøve med"


def tell(rec: Row, asked: Row, answer: Row, steps: str) -> str:
    """Beskeden til den store model."""
    files = "\n".join(f"- {a.get('name')}: {a.get('path')}" for a in asked.get("attachments") or ())
    said = str(answer.get("content") or "").strip()
    return "\n\n".join(filter(None, (
        f"{rec['smart']['by']}, en mindre model, har lige prøvet at løse brugerens besked uden held. Du er en større model, og du tager over nu. Brugeren har ikke skrevet noget nyt.",
        f"Brugerens besked:\n<<<\n{str(asked.get('content') or '').strip() or '(kun filer)'}\n>>>",
        f"Vedhæftede filer:\n{files}" if files else "",
        f"Den mindre model svarede:\n<<<\n{said[:6000] or '(ingenting)'}\n>>>",
        steps.strip(),
        str(rec.get("note") or ""),
        "Undersøg det nu selv fra bunden, og gentag ikke dens gæt. Se først efter, hvad der allerede er gjort (filer, kommandoer, git, beskeder, systemer), og gør ikke noget to gange. "
        "Giv så hele svaret. Brugeren kan se, at du har taget over, så det behøver du ikke forklare. Skriv ikke linjen, der begynder med [hubben].",
    )))
