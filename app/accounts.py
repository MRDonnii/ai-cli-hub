"""Alle konti ét sted: hvem de er hos, hvor deres login ligger, og hvordan programmet startes med netop den konto.

Den første konto hos Claude, ChatGPT og Gemini bruger programmets egen mappe, så terminalen og hubben deler login.
Resten har hver deres mappe og står i DATA_DIR/accounts.json. En fjernet konto får slettet sit login. Kun dens id bliver
stående med "removed", så gamle samtaler stadig kan læses, og så id'et aldrig gives til en anden konto.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shlex
import threading
import time
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
FILE = DATA_DIR / "accounts.json"

FAMILIES: dict[str, dict[str, Any]] = {
    "claude": {"name": "Claude", "long": "Claude Code", "vendor": "Anthropic", "login": ".credentials.json",
               "colors": ("#d97757", "#c084fc", "#f472b6", "#fb923c", "#facc15"),
               "share": ("CLAUDE.md", "settings.json", "skills", "agents", "commands")},
    "codex": {"name": "ChatGPT", "long": "Codex / GPT", "vendor": "OpenAI", "login": "auth.json",
              "colors": ("#10a37f", "#14b8a6", "#84cc16", "#22d3ee", "#a3e635"),
              "share": ("AGENTS.md", "config.toml", "skills", "rules", "prompts")},
    "agy": {"name": "Gemini", "long": "Antigravity CLI (agy)", "vendor": "Google", "login": "antigravity-cli/antigravity-oauth-token", "also": ("jetski-standalone-oauth-token",),
            "colors": ("#60a5fa", "#818cf8", "#38bdf8", "#93c5fd", "#a5b4fc"),
            "share": ("GEMINI.md", "config/skills", "config/plugins", "config/mcp_config.json", "antigravity-cli/settings.json")},
    "grok": {"name": "Grok", "long": "Grok (xAI)", "vendor": "xAI", "login": "auth.json", "also": ("api-key", "auth-xai-subscription-token.json"),
             "colors": ("#f59e0b", "#fb923c", "#f97316", "#eab308", "#fde047"),
             "share": ("config.toml", "AGENTS.md", "skills", "rules", "commands")},
}
# Dem, der altid er kendt. `second` er den ekstra plads fra før 4.26: den vises kun, når der er logget ind på den.
_FIXED: tuple[dict[str, Any], ...] = (
    {"id": "claude-primary", "family": "claude", "home": ".claude", "base": True},
    {"id": "claude-secondary", "family": "claude", "home": ".claude-secondary", "second": True},
    {"id": "codex", "family": "codex", "home": ".codex", "base": True},
    {"id": "codex-2", "family": "codex", "home": ".codex-secondary", "second": True},
    {"id": "agy", "family": "agy", "home": ".gemini", "base": True},
    {"id": "grok", "family": "grok", "home": ".grok", "base": True},
)
_BASE = {a["family"]: a["id"] for a in _FIXED if a.get("base")}
_CLEAR = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
_cache: tuple[Any, list[dict[str, Any]]] = (None, [])


_lock = threading.Lock()
_FOLDER = re.compile(rf"\.({'|'.join(FAMILIES)})-konto-(\d+)")


def key(account_id: str | None) -> str:
    return "codex" if account_id == "codex-1" else str(account_id or "")


def _stored() -> list[dict[str, Any]]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [a for a in data if isinstance(a, dict) and a.get("id") and a.get("family") in FAMILIES] if isinstance(data, list) else []


def everyone() -> list[dict[str, Any]]:
    """Alle konti, også fjernede. Læses mange gange, så filen læses kun igen, når den er ændret."""
    global _cache
    try:
        st = FILE.stat()
        sig: Any = (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        sig = ""
    if _cache[0] != sig or not _cache[1]:
        saved = {a["id"]: a for a in _stored()}
        fixed = [{**f, **{k: v for k, v in saved.pop(f["id"], {}).items() if k in ("removed", "used", "paused")}} for f in _FIXED]
        rows = [*fixed, *(a for a in saved.values() if re.fullmatch(r"[a-z]+-\d+", a["id"]) and re.fullmatch(r"\.[a-z]+-konto-\d+", str(a.get("home"))))]
        rows += _found({a["id"] for a in rows}, rows)
        order = list(FAMILIES)
        _cache = (sig, sorted(rows, key=lambda a: order.index(a["family"])))
    return _cache[1]


def _found(known: set[str], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Konti, der har en mappe, men mangler i filen, fordi den er gået i stykker eller er fra en ældre sikkerhedskopi."""
    try:
        there = sorted((int(m[2]), m[1]) for p in HOME.glob(".*-konto-*") if (m := _FOLDER.fullmatch(p.name)) and p.is_dir())
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for n, fam in there:
        if f"{fam}-{n}" not in known:
            taken = {1, 2, *(int(a.get("no") or 0) for a in [*rows, *out] if a["family"] == fam)}
            out.append({"id": f"{fam}-{n}", "family": fam, "home": f".{fam}-konto-{n}", "no": next(i for i in range(3, 999) if i not in taken)})
    return out


def get(account_id: str | None) -> dict[str, Any] | None:
    wanted = key(account_id)
    return next((a for a in everyone() if a["id"] == wanted), None)


def family(account_id: str | None) -> str:
    """claude, codex, agy, grok eller ollama. Også for en konto, der ikke findes mere."""
    return str(account_id or "").split("-", 1)[0]


def gone(account_id: str | None) -> bool:
    """Fjernet, eller slet ikke på listen. Der må ikke svares med den."""
    acc = get(account_id)
    return bool(acc.get("removed")) if acc else family(account_id) in FAMILIES


def is_claude(account_id: str | None) -> bool:
    return family(account_id) == "claude"


def is_codex(account_id: str | None) -> bool:
    return family(account_id) == "codex"


def is_agy(account_id: str | None) -> bool:
    return family(account_id) == "agy"


def is_grok(account_id: str | None) -> bool:
    return family(account_id) == "grok"


def home(account_id: str | None) -> Path:
    acc = get(account_id)
    if acc is None and re.fullmatch(rf"({'|'.join(FAMILIES)})-\d+", str(account_id)):  # dens egen mappe, aldrig en anden kontos login
        return HOME / ".{}-konto-{}".format(*str(account_id).split("-"))
    if acc is None:  # samtaler fra en konto, listen ikke kender: brug den første hos samme udbyder
        acc = get(_BASE.get(family(account_id), "")) or _FIXED[0]
    return HOME / acc["home"]


def guest_home(account_id: str) -> Path:
    """Mappen til gæsternes samtaler med ChatGPT, så ejerens egne regler og skills ikke følger med. Laves af chat_mode.py."""
    return DATA_DIR / f"gaest-{key(account_id)}"


def login_file(account_id: str) -> Path:
    return home(account_id) / FAMILIES[family(account_id)]["login"]


def grok_api_key_file(account_id: str) -> Path:
    return home(account_id) / "api-key"


def grok_api_key(account_id: str) -> str:
    try:
        val = grok_api_key_file(account_id).read_text(encoding="utf-8").strip()
        if val:
            return val
    except OSError:
        pass
    acc = get(account_id)
    if acc and acc.get("base"):
        return os.environ.get("XAI_API_KEY", "").strip()
    return ""


def save_grok_api_key(account_id: str, api_key: str) -> None:
    if not is_grok(account_id):
        raise ValueError("API-nøgle er kun til Grok-konti")
    cleaned = api_key.strip()
    if len(cleaned) < 12 or any(ch.isspace() for ch in cleaned):
        raise ValueError("Indsæt en gyldig xAI API-nøgle.")
    folder = home(account_id)
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    target = grok_api_key_file(account_id)
    tmp = target.with_name(target.name + ".hub-tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(cleaned + "\n")
    tmp.replace(target)


def logged_in(account_id: str) -> bool:
    acc = get(account_id)
    if not acc or acc.get("removed"):
        return False
    try:
        if login_file(acc["id"]).stat().st_size > 10:
            return True
    except OSError:
        pass
    if acc["family"] == "grok":
        return len(grok_api_key(acc["id"])) >= 12
    return False


def _has_past(acc: dict[str, Any]) -> bool:
    return any((HOME / acc["home"] / d).is_dir() for d in ("projects", "sessions", "antigravity-cli/brain"))


def shown(acc: dict[str, Any]) -> bool:
    """Står den på listen under Konti og login? En plads, som ingen har logget ind på, gør ikke."""
    if acc.get("removed"):
        return False
    # Et login, der er forsvundet, skal kunne laves igen, så en konto bliver stående, når den først har været i brug.
    return bool(logged_in(acc["id"]) or acc.get("used") or acc.get("paused") or (acc.get("base") and _has_past(acc)))


def is_paused(account_id: str | None) -> bool:
    """Er kontoen sat på pause? Så opfører den sig i resten af hubben, som om den ikke er installeret."""
    if account_id == "ollama":
        from app import ollama_manager

        return ollama_manager.is_paused()
    acc = get(account_id)
    return bool(acc and acc.get("paused") and not acc.get("removed"))


def active(acc: dict[str, Any] | str | None) -> bool:
    """Vises i hubben og må bruges til svar, kvoter, Puls og terminaler."""
    row = get(acc) if isinstance(acc, str) else acc
    return bool(row and shown(row) and not row.get("paused"))


def family_paused(fam: str) -> bool:
    """Er alle viste konti hos denne udbyder sat på pause (mindst én)?"""
    vis = [a for a in everyone() if a["family"] == fam and shown(a)]
    return bool(vis) and all(a.get("paused") for a in vis)


def listed(fam: str = "", include_paused: bool = False) -> list[dict[str, Any]]:
    return [a for a in everyone() if shown(a) and (include_paused or not a.get("paused")) and (not fam or a["family"] == fam)]


def ids(fam: str) -> list[str]:
    """Alle id'er hos en udbyder, også fjernede, så gamle samtaler stadig kan læses."""
    return [a["id"] for a in everyone() if a["family"] == fam]


def homes(fam: str) -> list[Path]:
    return [home(i) for i in ids(fam)]


def number(account_id: str) -> int:
    """Kontoens nummer hos udbyderen, når den ikke har et navn. Det skifter ikke, når en anden konto fjernes."""
    acc = get(account_id) or {}
    return 1 if acc.get("base") or acc.get("removed") or not acc else int(acc.get("no") or 2)


def codex_tag(account_id: str) -> str:
    """Det, kontoens projekter hedder i hubbens projektnøgler. De to første navne er fra før."""
    return {"codex": "gpt", "codex-2": "gpt2"}.get(key(account_id), f"gpt{key(account_id).split('-')[-1]}")


def codex_tags() -> list[tuple[Path, str]]:
    return [(home(i), codex_tag(i)) for i in ids("codex")]


def who(account_id: str) -> str:
    """Mailadressen på den, der er logget ind. Tom, når programmet ikke har skrevet den ned."""
    acc = get(account_id)
    if not acc or not logged_in(acc["id"]):
        return ""
    try:
        if acc["family"] == "claude":
            info = json.loads(((HOME if acc.get("base") else home(acc["id"])) / ".claude.json").read_text(encoding="utf-8"))
            return str((info.get("oauthAccount") or {}).get("emailAddress") or "")
        if acc["family"] == "codex":
            middle = json.loads(login_file(acc["id"]).read_text(encoding="utf-8"))["tokens"]["id_token"].split(".")[1]
            return str(json.loads(base64.urlsafe_b64decode(middle + "=" * (-len(middle) % 4))).get("email") or "")
        if acc["family"] == "grok":
            if login_file(acc["id"]).is_file() and login_file(acc["id"]).stat().st_size > 10:
                info = json.loads(login_file(acc["id"]).read_text(encoding="utf-8"))
                for k in ("email", "user_email", "username"):
                    if info.get(k):
                        return str(info[k])
                if isinstance(info.get("user"), dict) and info["user"].get("email"):
                    return str(info["user"]["email"])
            elif grok_api_key(acc["id"]):
                return "xAI API-nøgle"
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    return ""


def color(account_id: str) -> str:
    fam = family(account_id)
    if fam not in FAMILIES:
        return "#94a3b8"
    known, colors = ids(fam), FAMILIES[fam]["colors"]
    return colors[(known.index(key(account_id)) if key(account_id) in known else 0) % len(colors)]


def usable(account_id: str) -> str:
    """Kontoen selv. Er den fjernet eller pauset, tager en anden aktiv konto hos samme udbyder over."""
    acc = get(account_id)
    if not acc or (not acc.get("removed") and not acc.get("paused")):
        return account_id
    return next((a["id"] for a in listed(acc["family"]) if logged_in(a["id"])), account_id)


# --- Start af programmet med en bestemt konto ---

def prepare(account_id: str) -> None:
    """En ny kontos mappe får de samme regler, skills og værktøjer som den første. Kun login og samtaler er dens egne."""
    acc = get(account_id)
    if not acc or acc.get("base") or acc.get("second"):
        return
    fam, mine = acc["family"], home(acc["id"])
    first = home(_BASE[fam])
    mine.mkdir(parents=True, exist_ok=True)
    os.chmod(mine, 0o700)
    for name in FAMILIES[fam]["share"]:
        if (first / name).exists() and not (mine / name).exists() and not (mine / name).is_symlink():
            (mine / name).parent.mkdir(parents=True, exist_ok=True)
            (mine / name).symlink_to(first / name)
    if fam == "claude" and not (mine / ".claude.json").exists():
        try:
            old = json.loads((HOME / ".claude.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = {}
        fresh = {"hasCompletedOnboarding": True, **{k: old[k] for k in ("mcpServers", "theme") if k in old}}
        with open(os.open(mine / ".claude.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(fresh, f, ensure_ascii=False)


def changes(account_id: str) -> dict[str, str]:
    """Det, der skal sættes i miljøet, for at programmet bruger kontoen. Tom for den første."""
    if (get(account_id) or {}).get("base"):
        return {}
    name = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "grok": "GROK_HOME"}.get(family(account_id))
    return {name: str(home(account_id))} if name else {}


def args(account_id: str) -> list[str]:
    """Gemini har ingen indstilling i miljøet. Dér vælges kontoen med et flag, som skal stå før alt andet."""
    return [f"--gemini_dir={home(account_id)}"] if is_agy(account_id) and not (get(account_id) or {}).get("base") else []


def environ(account_id: str, env: dict[str, str]) -> dict[str, str]:
    """Retter `env` til kontoen."""
    fam = family(account_id)
    # Med en nøglering ville alle Gemini-konti dele ét login. Uden ligger det i hver sin mappe.
    drop = _CLEAR if fam == "claude" else ("CODEX_HOME",) if fam == "codex" else ("GROK_HOME", "XAI_API_KEY") if fam == "grok" else ("DBUS_SESSION_BUS_ADDRESS",) if args(account_id) else ()
    for name in drop:
        env.pop(name, None)
    prepare(account_id)
    env.update(changes(account_id))
    if fam == "grok":
        has_oauth = False
        try:
            has_oauth = login_file(account_id).stat().st_size > 10
        except OSError:
            pass
        if not has_oauth and (api_key := grok_api_key(account_id)):
            env["XAI_API_KEY"] = api_key
    return env


def shell(account_id: str, command: str) -> str:
    """Kommandoen til en terminal."""
    fam = family(account_id)
    clear = " ".join(_CLEAR) if fam == "claude" else "CODEX_HOME" if fam == "codex" else "GROK_HOME XAI_API_KEY" if fam == "grok" else ""
    if fam == "agy" and args(account_id):
        clear, command = "DBUS_SESSION_BUS_ADDRESS", re.sub(r"\bagy\b", f"agy {shlex.quote(args(account_id)[0])}", command, count=1)
    parts = [f"unset {clear}"] if clear else []
    parts += [f"export {k}={shlex.quote(v)}" for k, v in changes(account_id).items()]
    return "; ".join([*parts, command])


# --- Tilføj og fjern ---

def _edit(change: Any) -> Any:
    from app.machines_manager import edit_json

    with _lock:
        if _broken():  # lægges til side, så der kan tilføjes og fjernes igen. Kontiene findes ud fra deres mapper
            FILE.replace(FILE.with_name(FILE.name + ".broken"))
            print("[AI-CLI-Hub] Listen over konti var ødelagt og er lavet forfra", flush=True)
        with edit_json(FILE, []) as rows:
            return change(rows)


def _broken() -> bool:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except OSError:
        return False
    except ValueError:
        return True
    return not isinstance(data, list) or not all(isinstance(a, dict) for a in data)


def _row(rows: list[dict[str, Any]], account_id: str) -> dict[str, Any]:
    row = next((r for r in rows if r.get("id") == account_id), None)
    if row is None:
        acc = get(account_id) or {}
        row = {k: acc[k] for k in ("id", "family", "home", "no") if k in acc}
        rows.append(row)
    return row


def remember() -> bool:
    """Husker, hvem der har været logget ind, så en konto med et udløbet login ikke forsvinder af sig selv. Sand, når der er en ny."""
    fresh = [a["id"] for a in everyone() if not a.get("used") and logged_in(a["id"])]
    try:
        if fresh:
            _edit(lambda rows: [_row(rows, i).update(used=int(time.time())) for i in fresh])
    except (OSError, RuntimeError) as exc:  # fx en fuld disk. Siden og loginnet skal virke alligevel
        print(f"[AI-CLI-Hub] Listen over konti kunne ikke gemmes: {exc}", flush=True)
        return False
    return bool(fresh)


def add(fam: str) -> str:
    """Giver en plads, der kan logges ind på. Den første plads bruges kun, når ingen har haft den."""
    if fam not in FAMILIES:
        raise ValueError("Ukendt udbyder")
    mine = [a for a in everyone() if a["family"] == fam]
    first = next(a for a in mine if a.get("base"))
    if not first.get("removed") and not shown(first):
        return first["id"]

    def change(rows: list[dict[str, Any]]) -> str:
        own = [r for r in rows if r.get("family") == fam and re.fullmatch(rf"\.{fam}-konto-\d+", str(r.get("home"))) and re.fullmatch(rf"{fam}-\d+", str(r.get("id")))]
        # En konto, der blev begyndt og aldrig logget ind på, bruges igen i stedet for at lave endnu en.
        again = next((r for r in own if not r.get("removed") and not r.get("used") and not logged_in(r["id"])), {})
        second = next((a for a in mine if a.get("second")), None)
        numbers = {1, *(int(r.get("no") or 0) for r in [*own, *mine] if not r.get("removed") and r.get("id") != again.get("id", "")), *([2] if second and not second.get("removed") and (shown(second) or _has_past(second)) else [])}
        free = next(i for i in range(2, 999) if i not in numbers)
        if again:
            again["no"] = free
            return str(again["id"])
        n = max([2, *(int(r["id"].rsplit("-", 1)[1]) for r in own)]) + 1  # nummer 2 er pladsen fra før
        while (HOME / f".{fam}-konto-{n}").exists():
            n += 1
        rows.append({"id": f"{fam}-{n}", "family": fam, "home": f".{fam}-konto-{n}", "no": free})
        return f"{fam}-{n}"

    made = _edit(change)
    prepare(made)
    return made


def set_paused(account_id: str, paused: bool) -> bool:
    """Sætter en konto på pause eller genoptager den igen. Loginnet røres ikke."""
    acc = get(account_id)
    if not acc or acc.get("removed"):
        raise KeyError(account_id)
    ts = int(time.time()) if paused else 0

    def _apply(rows: list[dict[str, Any]]) -> bool:
        row = _row(rows, acc["id"])
        if paused:
            row["paused"] = ts
            row.setdefault("used", ts)
        else:
            row.pop("paused", None)
        return paused

    res = _edit(_apply)
    global _cache
    _cache = (None, [])
    return bool(res)


def remove(account_id: str) -> None:
    """Fjerner kontoen helt: loginnet slettes fra disken, og den kan ikke hentes tilbage. Kun gamle samtaler bliver liggende."""
    acc = get(account_id)
    if not acc or acc.get("removed"):
        raise KeyError(account_id)
    # Loginnet først. Kan det ikke slettes, skal kontoen blive på listen, så ingen tror, den er væk.
    for name in (FAMILIES[acc["family"]]["login"], *FAMILIES[acc["family"]].get("also", ())):
        (HOME / acc["home"] / name).unlink(missing_ok=True)
    if acc["family"] == "claude" and not acc.get("base"):
        _forget_who(HOME / acc["home"] / ".claude.json")

    def _mark(rows: list[dict[str, Any]]) -> None:
        row = _row(rows, acc["id"])
        row.pop("paused", None)
        row.update(removed=int(time.time()))

    _edit(_mark)


def _forget_who(file: Path) -> None:
    """Mailadressen står i Claudes egne indstillinger ved siden af loginnet."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if data.pop("oauthAccount", None) is None:
            return
        tmp = file.with_name(file.name + ".hub-tmp")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        tmp.replace(file)
    except (OSError, ValueError, AttributeError):
        pass
