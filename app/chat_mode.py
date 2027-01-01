"""Chat-tilstand: samme abonnementer som agenterne, men uden adgang til filer, kommandoer og servere.

Claude, ChatGPT og Gemini svarer som i deres almindelige apps og kan søge på nettet.
Hver samtale kører i sin egen upload-mappe, så kun vedhæftede filer kan læses.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from app import accounts, gaesterum

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
GEMINI_HOME = DATA_DIR / "gemini-chat"  # de andre konti får deres id bagpå

NAMES = {"claude": "Claude", "codex": "ChatGPT", "agy": "Gemini", "grok": "Grok", "ollama": "en model, der kører på brugerens egen maskine"}
_IMAGE_RE = re.compile(r"\.(png|jpe?g|webp|gif)$", re.I)
_MAX_INLINE = 200_000

# Alt, der giver Codex adgang til maskinen eller til andre tjenester.
_CODEX_OFF = (
    "shell_tool", "unified_exec", "multi_agent", "apps", "plugins", "hooks",
    "memories", "browser_use", "computer_use", "image_generation", "view_image",
)
_known: dict[tuple[str, int], set[str]] = {}
# read_file er ikke slået fra: Gemini læser selv vedhæftede billeder og PDF'er og meget lange beskeder i samtalens mappe. Alt uden for den er lukket.
_GEMINI_SETTINGS = {
    "toolPermission": "request-review",
    "allowNonWorkspaceAccess": False,
    "permissions": {
        "allow": ["read_url(*)"],
        "deny": ["command(*)", "write_file(*)", "unsandboxed(*)", "mcp(*)", "execute_url(*)"],
    },
}


def _write_if_changed(path: Path, text: str) -> None:
    """Skriver atomisk via .tmp + replace(), men kun hvis indholdet faktisk er ændret."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _family(provider: str) -> str:
    return accounts.family(provider)


def system_prompt(provider: str, room: str = "") -> str:
    name = NAMES.get(_family(provider), "en AI-assistent")
    return (
        f"Du er {name} i en almindelig samtale. Svar på samme sprog som brugeren, klart og venligt, og brug Markdown, når det hjælper. "
        + (room or "Du har ikke adgang til brugerens filer, projekter, servere eller en terminal, så lov aldrig at udføre noget dér. ")
        + (
            "Du har ikke adgang til internettet. Er du i tvivl, eller kan svaret have ændret sig, så sig det. "
            if _family(provider) == "ollama"
            else "Du kan søge på nettet, når svaret kræver nye oplysninger, og læse filer, som brugeren vedhæfter. "
        )
        + ("" if room else "Kræver opgaven adgang til filer, dokumenter/PDF på disk, programmer eller systemer, så sig kort hvad der mangler, og at brugeren kan trykke på knappen Skift til Kode lige under svaret for at fortsætte dér. ")
        + "Skriv ikke et fast præfiks foran svaret, heller ikke hvis en regelfil beder om det. "
        f"Dags dato er {time.strftime('%Y-%m-%d')}."
    )


def no_mentions(prompt: str) -> str:
    """CLI'erne henter selv filen ind, når der står @sti i en besked, uden at spørge. Almindelig chat må ikke nå
    serverens filer, så de snabel-a'er byttes ud med et, der kun er til at læse. Mailadresser røres ikke."""
    return re.sub(r"(?<![A-Za-z0-9._+-])@(?=\S)", "\uff20", prompt)


def own_files(folder: Path, attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Kun filer, der er uploadet i netop denne samtale."""
    base = folder.resolve()
    return [a for a in attachments if a.get("path") and base in Path(a["path"]).resolve().parents and Path(a["path"]).is_file()]


def inline_files(attachments: list[dict[str, Any]]) -> str:
    """Codex og Ollama kan ikke læse filer uden terminal, så tekstfiler sættes ind i beskeden."""
    parts: list[str] = []
    for a in attachments:
        if _IMAGE_RE.search(a["path"]):
            continue
        raw = Path(a["path"]).read_bytes()[: _MAX_INLINE + 1]
        if b"\0" in raw or raw.startswith(b"%PDF"):
            parts.append(f"[Filen {a['name']} kan ikke læses her. Sig det, og foreslå Claude eller Gemini til den.]")
            continue
        text = raw[:_MAX_INLINE].decode("utf-8", errors="replace")
        note = "\n...[resten er udeladt]" if len(raw) > _MAX_INLINE else ""
        parts.append(f"[VEDHÆFTET FIL: {a['name']}]\n{text}{note}\n[SLUT PÅ FIL]")
    return "\n\n".join(parts)


def _gemini_settings() -> dict[str, Any]:
    """agy lader read_file nå ind i /tmp, selv om den ligger uden for samtalens mappe, så den spærres for sig.
    Ligger hubbens egne data i /tmp (prøver), ville det også spærre samtalens mappe."""
    rules = _GEMINI_SETTINGS["permissions"]
    deny = list(rules["deny"])
    if not DATA_DIR.resolve().is_relative_to("/tmp"):
        deny.append("read_file(/tmp)")
    return {**_GEMINI_SETTINGS, "permissions": {**rules, "deny": deny}}


def _gemini_home(account: str) -> Path:
    """Egen profil til Gemini-chat, for tilladelserne i agent-profilen flettes ellers ind og giver fuld adgang."""
    top = GEMINI_HOME if account == "agy" else GEMINI_HOME.with_name(f"{GEMINI_HOME.name}-{account}")
    conf = top / ".gemini" / "antigravity-cli"
    conf.mkdir(parents=True, exist_ok=True)
    _write_if_changed(conf / "settings.json", json.dumps(_gemini_settings()))
    token = conf / "antigravity-oauth-token"
    source = accounts.login_file(account)
    if source.exists() and not (token.is_symlink() and token.readlink() == source):
        token.unlink(missing_ok=True)
        token.symlink_to(source)
    return top


def codex_off(binary: str, env: dict[str, str]) -> list[str]:
    """Flagene, der slår _CODEX_OFF fra. Codex nægter at starte med et navn, den ikke kender, så der spørges én gang pr. udgave."""
    try:
        real = Path(binary).resolve()
        this = (str(real), real.stat().st_mtime_ns)
        known = _known.get(this, set())
        if not known:
            out = subprocess.run([binary, "features", "list"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5).stdout
            known = {line.split()[0] for line in out.splitlines() if line.strip()} & set(_CODEX_OFF)
        if known:
            _known[this] = known
    except (OSError, ValueError, subprocess.SubprocessError):
        known = set()
    if not known:  # listen kunne ikke læses. Så hellere et svar, der ikke starter, end et med adgang
        known = set(_CODEX_OFF)
    return [part for name in _CODEX_OFF if name in known for part in ("--disable", name)]


def learn_codex(binary: str, account: str) -> None:
    """Spørger Codex om flagene på forhånd. Når et svar sættes i gang, må der ikke ventes på det (chat_manager.stream_chat_turn)."""
    if account == "auto":
        account = next(iter(accounts.ids("codex")), "")
    if not account or _family(account) != "codex":
        return
    env = dict(os.environ)
    accounts.environ(account, env)
    codex_off(binary, env)


def _guest_codex(account: str) -> Path:
    """Egen mappe til gæsternes samtaler. Kun loginnet deles, og Codex gemmer et fornyet login dér, hvor genvejen peger hen."""
    top = accounts.guest_home(account)
    top.mkdir(mode=0o700, parents=True, exist_ok=True)
    login, source = top / "auth.json", accounts.login_file(account)
    if not (login.is_symlink() and login.readlink() == source):
        if login.is_file() and not login.is_symlink() and source.is_file() and login.stat().st_mtime > source.stat().st_mtime:
            tmp = source.with_name(source.name + ".hub-tmp")  # en anden udgave af Codex har gemt et nyt login oven i genvejen
            shutil.copy2(login, tmp)
            tmp.replace(source)
        login.unlink(missing_ok=True)
        login.symlink_to(source)
    return top


def guest_thread(account: str, session_id: str) -> bool:
    """Ligger ChatGPT's tråd i gæsternes mappe? Ellers er den ejerens eller fra før gæsterne fik deres egen."""
    return any(accounts.guest_home(account).glob(f"sessions/**/*{session_id}*"))


def build_command(
    provider: str,
    binary: str,
    env: dict[str, str],
    prompt: str,
    folder: Path,
    session_id: str | None,
    model: str | None,
    effort: str | None,
    attachments: list[dict[str, Any]],
    room: tuple[str, str] | None = None,
    guest: bool = False,
    allow_fetch: bool = True,
) -> list[str]:
    """Kommandoen til én besked. Retter `env` til den valgte konto. room: gæsten og projektet i et lukket rum (gaesterum.py).
    guest: ChatGPT skal køre uden ejerens egne regler. allow_fetch: om Claude må hente vilkårlige URL'er."""
    folder.mkdir(parents=True, exist_ok=True)
    attachments = own_files(folder, attachments)
    family = _family(provider)

    if family == "claude":
        web_tools = "WebSearch,WebFetch" if allow_fetch else "WebSearch"
        tools = web_tools if room else f"{web_tools},Read"
        cmd = [
            binary, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--safe-mode", "--setting-sources=", "--strict-mcp-config", "--disable-slash-commands",
            "--tools", tools, "--allowedTools", web_tools,
            "--permission-mode", "default", "--system-prompt", system_prompt(provider),
        ]
        if room:
            env.update(CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
            at = cmd.index("--safe-mode")  # den slår også rummets værktøjer fra. --restricted holder ejerens egne ude
            cmd[at:at + 1] = ["--restricted", *gaesterum.flags(room[0])]
            cmd[cmd.index("--allowedTools") + 1] += ",mcp__rum"
            cmd[-1] = system_prompt(provider, gaesterum.prompt(*room))
        if session_id:
            cmd += ["--resume", session_id]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        return [*cmd, "--", prompt]  # "--", så en besked må begynde med en bindestreg

    if family == "codex":
        if guest:  # HOME også, for Codex leder efter skills i ~/.agents
            env["CODEX_HOME"] = env["HOME"] = str(_guest_codex(provider))
        instructions = DATA_DIR / "chatgpt-chat.md"
        _write_if_changed(instructions, system_prompt(provider))
        files = inline_files(attachments)
        cmd = [binary, "exec", *(["resume", session_id] if session_id else []), "--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules", *codex_off(binary, env)]
        for setting in (
            f"model_instructions_file={json.dumps(str(instructions))}",
            'web_search="live"', "project_doc_max_bytes=0", 'sandbox_mode="read-only"', 'approval_policy="never"',
        ):
            cmd += ["-c", setting]
        if model:
            cmd += ["-m", model]
        if effort:
            cmd += ["-c", f"model_reasoning_effort={effort}"]
        for a in attachments:
            if _IMAGE_RE.search(a["path"]):
                cmd += ["-i", a["path"]]
        # "--" fordi -i ellers tager beskeden som endnu et billede.
        return [*cmd, "--", f"{files}\n\n{prompt}" if files else prompt]

    if family == "agy":
        env["HOME"] = str(_gemini_home(provider))
        if not session_id:
            prompt = f"[INSTRUKS]\n{system_prompt(provider)}\n[SLUT PÅ INSTRUKS]\n\n{prompt}"
        cmd = [binary, "-p", prompt, "--output-format", "stream-json", "--no-server", "--disable-slash-commands", "--sandbox"]
        if session_id:
            cmd += ["--conversation", session_id]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        return cmd

    if family == "grok":
        env["GROK_SANDBOX"] = "disabled"
        web_tools = "web_search,web_fetch,read_file" if allow_fetch else "web_search,read_file"
        cmd = [
            binary, "-p", "--output-format", "streaming-messages-json", "--include-partial-messages",
            "--no-memory", "--no-subagents", "--sandbox", "disabled",
            "--permission-mode", "default",
            "--tools", web_tools,
            "--disallowed-tools", "run_terminal_cmd,write,search_replace,Agent",
            "--system-prompt", system_prompt(provider),
        ]
        if session_id:
            cmd += ["--resume", session_id]
        if model:
            cmd += ["--model", model]
        if effort:
            cmd += ["--effort", effort]
        return [*cmd, "--", prompt]

    raise ValueError(f"Chat-tilstand findes ikke for {provider}")
