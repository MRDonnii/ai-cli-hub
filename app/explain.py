"""Siger med almindelige ord, hvad et arbejdstrin gør, når AI'en ikke selv har skrevet det.

Claude beskriver sine kommandoer. ChatGPT skriver det som en # linje i kommandoen, og værktøjer har kun et teknisk navn.
Alle sætninger herfra skal også stå i static/en.json.
"""
from __future__ import annotations

import re
import shlex
from typing import Any

ABOUT = 60

# --- Kommandoer ---
_NOTE = re.compile(r"(?:^|[;\n]|&&)[ \t]*#(?!!)[ \t]*([^\n]+)")
_LEAD = re.compile(r"^\s*(?:(?:cd|pushd|export|umask|source|\.|set|trap|unset)\b[^;&|\n]*(?:;|&&|\|\||\n)|[A-Za-z_]\w*=(?:\"[^\"]*\"|'[^']*'|\$\([^)]*\)|[^\s;&|]*)\s*(?:;|&&|\n|(?=\S))|\n|;)\s*")
_WRAP = {"sudo", "nohup", "time", "nice", "ionice", "env", "command", "exec", "stdbuf", "setsid"}
_READ = {"cat", "head", "tail", "less", "more", "wc", "jq", "awk", "nl", "strings", "xxd"}
_TEST = {"pytest", "vitest", "jest", "playwright", "ctest"}
_PLAIN = {
    "ls": "Ser hvilke filer der er", "find": "Leder efter filer", "tree": "Ser hvilke filer der er", "stat": "Ser hvilke filer der er", "file": "Ser hvilke filer der er",
    "df": "Ser hvor meget plads der er", "du": "Ser hvor meget plads der er", "grep": "Søger i filerne", "rg": "Søger i filerne", "ugrep": "Søger i filerne",
    "cp": "Kopierer filer", "rsync": "Kopierer filer", "scp": "Kopierer filer", "rclone": "Kopierer filer", "mv": "Flytter filer", "rm": "Sletter filer", "mkdir": "Opretter en mappe",
    "tar": "Pakker filer", "zip": "Pakker filer", "unzip": "Pakker filer ud", "diff": "Sammenligner filer", "cmp": "Sammenligner filer", "chmod": "Retter adgangen til filer", "chown": "Retter adgangen til filer",
    "ps": "Ser hvad der kører", "top": "Ser hvad der kører", "free": "Ser hvad der kører", "pgrep": "Ser hvad der kører", "uptime": "Ser hvad der kører", "ss": "Ser hvad der kører",
    "kill": "Stopper et program", "pkill": "Stopper et program", "sleep": "Venter lidt", "which": "Ser om et program er installeret", "ping": "Tjekker forbindelsen", "dig": "Tjekker forbindelsen", "nc": "Tjekker forbindelsen",
    "make": "Bygger programmet", "xcodebuild": "Bygger programmet", "gradle": "Bygger programmet", "tsc": "Tjekker koden for fejl", "eslint": "Tjekker koden for fejl", "ruff": "Tjekker koden for fejl",
    "proeverum": "Prøver det i et prøverum", "testmaskine": "Prøver det på en testmaskine", "udbyder": "Beder en anden AI om hjælp", "husk": "Bruger din huskeliste", "browser": "Bruger din browser", "pc": "Bruger din computer", "usb": "Bruger en USB-enhed",
    "ffmpeg": "Behandler lyd eller video", "sqlite3": "Slår op i en database", "psql": "Slår op i en database", "mysql": "Slår op i en database", "apt": "Installerer et program", "apt-get": "Installerer et program", "brew": "Installerer et program",
}
_SUB = {
    "git": {"status": "Ser på ændringerne i koden", "diff": "Ser på ændringerne i koden", "log": "Ser på ændringerne i koden", "show": "Ser på ændringerne i koden", "blame": "Ser på ændringerne i koden",
            "add": "Gemmer ændringerne i koden", "commit": "Gemmer ændringerne i koden", "push": "Lægger koden op", "pull": "Henter koden", "fetch": "Henter koden", "clone": "Henter koden", "": "Arbejder med kodens versioner"},
    "docker": {"ps": "Ser hvilke programmer der kører", "logs": "Læser et programs log", "inspect": "Ser på et programs opsætning", "restart": "Genstarter et program", "stop": "Stopper et program",
               "build": "Bygger programmet", "": "Arbejder med programmerne på serveren"},
    "systemctl": {"status": "Ser hvilke programmer der kører", "restart": "Genstarter et program", "stop": "Stopper et program", "": "Arbejder med programmerne på serveren"},
    "gh": {"run": "Følger bygningen på GitHub", "release": "Arbejder med en udgivelse på GitHub", "": "Arbejder på GitHub"},
}
_BUILD = {"test": "Kører prøverne", "build": "Bygger programmet", "install": "Henter det, programmet skal bruge", "ci": "Henter det, programmet skal bruge", "i": "Henter det, programmet skal bruge",
          "add": "Henter det, programmet skal bruge", "lint": "Tjekker koden for fejl", "vet": "Tjekker koden for fejl", "check": "Tjekker koden for fejl", "typecheck": "Tjekker koden for fejl", "get": "Henter det, programmet skal bruge"}
_BUILDERS = {"npm", "pnpm", "yarn", "bun", "go", "cargo", "swift", "flutter", "pip", "pip3", "uv", "dotnet"}


def note(command: str) -> str:
    """Den forklaring, der står som en # linje i begyndelsen af kommandoen."""
    for hit in _NOTE.finditer("\n".join(command.split("\n")[:4])[:600]):
        said = hit[1].strip(" #-=")
        if len(said) >= 8 and " " in said and re.match(r"[A-Za-zÆØÅæøåÀ-ÿ]", said) and not re.search(r"[{}$]|&&|=>|noqa|shellcheck", said):
            return said[0].upper() + said[1:]
    return ""


def _words(command: str) -> list[str]:
    for _ in range(12):
        shorter = _LEAD.sub("", command, count=1)
        if shorter == command or not shorter.strip():
            break
        command = shorter
    line = re.split(r"\n|;|&&|\|\|?|<<", command.strip(), maxsplit=1)[0]
    try:
        words = shlex.split(line)
    except ValueError:
        words = line.split()
    while words:
        name = words[0].rsplit("/", 1)[-1]
        if name in _WRAP or re.fullmatch(r"[A-Za-z_]\w*=.*", words[0]):
            words = words[1:]
        elif name == "timeout" and len(words) > 2:
            words = words[next((i for i, w in enumerate(words) if i and re.fullmatch(r"[\d.]+[smhd]?", w)), 1) + 1:]
        elif name in ("bash", "sh", "zsh") and len(words) > 2 and re.fullmatch(r"-l?c", words[1]):
            return _words(words[2])
        else:
            break
    return words


def _host(words: list[str]) -> str:
    skip = False
    for w in words[1:]:
        if skip:
            skip = False
        elif w.startswith("-"):
            skip = w in ("-o", "-i", "-p", "-l", "-F", "-J", "-L", "-R")
        else:
            return w.rsplit("@", 1)[-1]
    return ""


def _file(words: list[str]) -> str:
    for w in reversed(words[1:]):
        name = w.rstrip("/").rsplit("/", 1)[-1]
        if not w.startswith("-") and re.fullmatch(r"[\w.@+ -]*\.\w{1,8}", name) and not re.fullmatch(r"[\d.,]+\w?", name):
            return name
    return ""


def command(text: str) -> dict[str, Any]:
    """{label, about, plain}. plain betyder, at sætningen er hubbens egen og kan oversættes. about er et navn, der sættes bagefter."""
    text = str(text or "")
    if said := note(text):
        return {"label": said}
    words = _words(text)
    if not words:
        return {}
    name, rest = words[0].rsplit("/", 1)[-1], [w for w in words[1:] if not w.startswith("-")]
    sub = rest[0] if rest else ""
    about = ""
    if name == "ssh":
        label, about = "Arbejder på en anden maskine", _host(words)
    elif name in ("curl", "wget"):
        link = next((w for w in words if re.match(r"https?://", w)), "")
        label, about = "Henter fra en adresse", re.sub(r"^https?://(?:[^/@]*@)?([^/?#]+).*$", r"\1", link)
    elif name == "sed" and not any(re.match(r"-\w*i|--in-place", w) for w in words[1:]) or name in _READ:
        label, about = "Læser en fil", _file(words)
    elif name == "sed":
        label, about = "Retter en fil", _file(words)
    elif name in _SUB:
        if name == "git" and "-C" in words:
            at = words.index("-C")
            rest = [w for w in words[at + 2:] if not w.startswith("-")]
            sub = rest[0] if rest else ""
        label = _SUB[name].get(sub) or _SUB[name][""]
    elif name in _TEST or (name == "npx" and sub in _TEST):
        label = "Kører prøverne"
    elif name == "npx":
        label, about = _PLAIN.get(sub, "Kører et program"), "" if sub in _PLAIN else sub
    elif name in _BUILDERS:
        key = rest[1] if sub == "run" and len(rest) > 1 else sub
        label = next((v for k, v in _BUILD.items() if key.split(":")[0] == k), "Kører et program")
        about = "" if label != "Kører et program" else name
    elif re.fullmatch(r"python[\d.]*|node|ruby|perl|php|deno", name):
        if "pytest" in words or "unittest" in words:
            label = "Kører prøverne"
        else:
            label, about = "Kører et lille program", _file(words[:3])
    elif name in ("for", "while", "if", "until", "echo", "printf", "{", "(", "["):
        label = "Kører et lille program"
    elif name in _PLAIN:
        label = _PLAIN[name]
    elif re.fullmatch(r"[\w.+-]{1,40}", name):
        label, about = "Kører et program", name
    else:
        return {}
    return {"label": label, "plain": True, **({"about": about[:ABOUT]} if about else {})}


# --- Værktøjer ---
_OWN = {
    "taskstop": "Stopper noget, der kører i baggrunden", "killshell": "Stopper noget, der kører i baggrunden",
    "taskoutput": "Ser til noget, der kører i baggrunden", "bashoutput": "Ser til noget, der kører i baggrunden", "manage_task": "Ser til noget, der kører i baggrunden",
    "command_status": "Ser til noget, der kører i baggrunden", "taskget": "Ser til noget, der kører i baggrunden", "tasklist": "Ser til noget, der kører i baggrunden",
    "monitor": "Holder øje med noget, der kører", "listagents": "Ser til hjælperne", "manage_subagents": "Ser til hjælperne", "sendmessage": "Skriver til en hjælper", "send_message": "Skriver til en hjælper",
    "define_subagent": "Gør en hjælper klar", "run_workflow": "Sætter et hold hjælpere i gang", "skill": "Slår en vejledning op", "toolsearch": "Finder de rigtige værktøjer",
    "schedule": "Sætter en påmindelse til sig selv", "schedulewakeup": "Sætter en påmindelse til sig selv", "croncreate": "Sætter en påmindelse til sig selv",
    "enter_plan_mode": "Lægger en plan", "enterplanmode": "Lægger en plan", "exit_plan_mode": "Er færdig med planen", "structuredoutput": "Afleverer resultatet",
    "senduserfile": "Sender en fil til dig", "generate_image": "Laver et billede", "browser_subagent": "Bruger en browser",
}
_SPECIAL = (  # det første, der passer på værktøjets navn
    (r"skill_guide|best_practice", "Læser vejledningen til {navn}"), (r"eval_template", "Regner en værdi ud i {navn}"), (r"history|statistics", "Ser på historikken i {navn}"),
    (r"traces?$", "Ser hvad en automation har gjort i {navn}"), (r"(get|list|read).*automation", "Læser en automation i {navn}"), (r"set_automation", "Retter en automation i {navn}"),
    (r"(get|list|read).*script", "Læser et script i {navn}"), (r"set_script", "Retter et script i {navn}"), (r"screenshot|camera_image", "Tager et billede fra {navn}"),
    (r"(get|list|read).*dashboard", "Læser en side i {navn}"), (r"set_dashboard", "Retter en side i {navn}"), (r"logs?$", "Læser loggen fra {navn}"),
    (r"call_service|call_event|set_light", "Styrer noget i {navn}"), (r"restart|reload", "Genstarter noget i {navn}"),
)
_VERBS = (
    ({"delete", "remove"}, "Sletter noget i {navn}"), ({"search", "find", "query"}, "Søger i {navn}"),
    ({"run", "execute", "exec", "batch"}, "Kører en kommando via {navn}"),
    ({"set", "update", "create", "write", "edit", "add", "put", "patch", "manage", "control", "action", "command", "call", "install"}, "Ændrer noget i {navn}"),
    ({"get", "list", "read", "fetch", "status", "state", "inspect", "overview", "health", "info", "load", "view", "index"}, "Henter oplysninger fra {navn}"),
)
_ABOUT = ("entity_id", "identifier", "machine", "container", "name", "query", "path", "url", "skill", "service", "title")


def _where(server: str) -> str:
    if re.search(r"home[-_ ]?assistant", server, re.I):
        return "Home Assistant"
    words = re.sub(r"[_-]+", " ", re.sub(r"^(claude_ai_|codex_)", "", server)).strip()
    return words[:1].upper() + words[1:]


def _about(given: dict[str, Any]) -> str:
    for key in _ABOUT:
        value = given.get(key)
        if isinstance(value, list) and value:
            value = value[0]
        if isinstance(value, str) and value.strip():
            text = " ".join(value.split())
            return text if len(text) <= ABOUT else f"{text[:ABOUT - 1]}…"
    return ""


def tool(name: str, given: dict[str, Any]) -> dict[str, Any]:
    """{label, navn, about, plain}. {navn} i sætningen er det sted, værktøjet hører til."""
    parts = [p for p in name.split("__") if p]
    about = _about(given)
    extra = {"plain": True, **({"about": about} if about else {})}
    if parts[:1] != ["mcp"] or len(parts) < 3:
        if own := _OWN.get(name.lower()):
            return {"label": own, **extra}
        return {}
    where, does = _where(parts[1]), parts[-1].lower()
    for pattern, said in _SPECIAL:
        if re.search(pattern, does):
            return {"label": said.format(navn=where), **extra}
    tokens = [t for t in re.split(r"[_.\W]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", parts[-1]).lower()) if t]
    for verbs, said in _VERBS:
        if verbs & set(tokens):
            return {"label": said.format(navn=where), **extra}
    return {"label": f"Bruger {where}", **extra}


def sentences() -> set[str]:
    """Alle hubbens egne sætninger, så en prøve kan se, at de også findes på engelsk."""
    import inspect
    here = {v for v in _PLAIN.values()} | {v for d in _SUB.values() for v in d.values()} | set(_BUILD.values()) | set(_OWN.values()) | {s for _, s in _SPECIAL} | {s for _, s in _VERBS}
    return here | set(re.findall(r'"((?:Arbejder|Henter|Læser|Retter|Kører)[^"{]*)"', inspect.getsource(command))) | {"Bruger {navn}"}
