"""Chat-tilstand: samme abonnementer som agenterne, men uden adgang til filer, kommandoer og servere.

Claude, ChatGPT og Gemini svarer som i deres almindelige apps og kan søge på nettet.
Hver samtale kører i sin egen upload-mappe, så kun vedhæftede filer kan læses.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from app import accounts, gaesterum

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
GEMINI_HOME = DATA_DIR / "gemini-chat"  # de andre konti får deres id bagpå

NAMES = {"claude": "Claude", "codex": "ChatGPT", "agy": "Gemini", "ollama": "en model, der kører på brugerens egen maskine"}
_IMAGE_RE = re.compile(r"\.(png|jpe?g|webp|gif)$", re.I)
_MAX_INLINE = 200_000

# Alt, der giver Codex adgang til maskinen eller til andre tjenester.
_CODEX_OFF = (
    "shell_tool", "unified_exec", "multi_agent", "apps", "plugins", "hooks",
    "memories", "browser_use", "computer_use", "image_generation",
)
_GEMINI_SETTINGS = {
    "toolPermission": "request-review",
    "allowNonWorkspaceAccess": False,
    "permissions": {
        "allow": ["read_url(*)"],
        "deny": ["command(*)", "write_file(*)", "unsandboxed(*)", "mcp(*)", "execute_url(*)"],
    },
}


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
        + ("" if room else "Kræver opgaven adgang til filer eller systemer, så sig, at brugeren kan skifte fra Chat til Agent under skrivefeltet. ")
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


def _gemini_home(account: str) -> Path:
    """Egen profil til Gemini-chat, for tilladelserne i agent-profilen flettes ellers ind og giver fuld adgang."""
    top = GEMINI_HOME if account == "agy" else GEMINI_HOME.with_name(f"{GEMINI_HOME.name}-{account}")
    conf = top / ".gemini" / "antigravity-cli"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "settings.json").write_text(json.dumps(_GEMINI_SETTINGS), encoding="utf-8")
    token = conf / "antigravity-oauth-token"
    source = accounts.login_file(account)
    if source.exists() and not (token.is_symlink() and token.readlink() == source):
        token.unlink(missing_ok=True)
        token.symlink_to(source)
    return top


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
) -> list[str]:
    """Kommandoen til én besked. Retter `env` til den valgte konto. room: gæsten og projektet i et lukket rum (gaesterum.py)."""
    folder.mkdir(parents=True, exist_ok=True)
    attachments = own_files(folder, attachments)
    family = _family(provider)

    if family == "claude":
        cmd = [
            binary, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--safe-mode", "--setting-sources=", "--strict-mcp-config", "--disable-slash-commands",
            "--tools", "WebSearch,WebFetch,Read", "--allowedTools", "WebSearch,WebFetch",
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
        instructions = DATA_DIR / "chatgpt-chat.md"
        instructions.write_text(system_prompt(provider), encoding="utf-8")
        files = inline_files(attachments)
        cmd = [binary, "exec", *(["resume", session_id] if session_id else []), "--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules"]
        for feature in _CODEX_OFF:
            cmd += ["--disable", feature]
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

    raise ValueError(f"Chat-tilstand findes ikke for {provider}")
