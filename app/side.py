"""En agent kan sætte agenter fra de andre udbydere i gang med en del af opgaven: kommandoen `udbyder`.

De kører som et hold gør, i hver sin skjulte samtale. Så står de i »Agenter i gang« med det, de laver lige nu, og kan
stoppes hver for sig. Starter en agent i stedet selv codex, agy eller claude, findes programmet her og kommer også med.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

FAMILIES = {"chatgpt": "codex", "codex": "codex", "gpt": "codex", "gemini": "agy", "agy": "agy", "claude": "claude", "grok": "grok", "x-grok": "grok", "xai": "grok", "ollama": "ollama"}
MOST = 6  # på samme tid i én samtale
KEEP_S = 86400
SCAN_S = 3.0
GONE_S = 30
MAX_STDIN_BYTES = 2 * 1024 * 1024  # 2 MB loft på opgavetekst

HELP = """udbyder: sæt en agent fra en anden udbyder (ChatGPT, Gemini, Claude eller Ollama) i gang med en del af opgaven.

  udbyder list                                  dem, der er logget ind på
  udbyder start <navn> "<hvad den laver>" [--mappe <sti>] [--model <model>] [--indsats low|medium|high] [--plan] [--timeout <sek>] < opgave.md
                                                kører til den er færdig, og skriver så dens svar

- <navn>: chatgpt, gemini, claude, ollama eller en bestemt konto fra udbyder list.
- "<hvad den laver>" er det, brugeren ser: 2-8 ord på brugerens sprog, f.eks. "Gennemgår serverens kode".
- --plan: skrivebeskyttet plan-tilstand (agenten må læse og analysere, men ikke ændre filer).
- --timeout <sek>: stop automatisk hvis agenten ikke er færdig inden for så mange sekunder (1-86400).
- Den ser ikke samtalen. Skriv alt, den skal vide, i opgaven, også hvad den ikke må. Den har de samme rettigheder som dig, medmindre --plan er sat.
- Skal flere arbejde på samme tid, så start hver for sig i baggrunden. Højst 6 ad gangen.
- Brug altid udbyder og ikke codex, agy eller claude direkte. Så kan brugeren se, hvem der arbejder på hvad, og stoppe dem."""

_side: dict[str, list[dict[str, Any]]] = {}  # samtale -> dem, der arbejder for den
_tasks: dict[str, asyncio.Task[Any]] = {}
_watch_tasks: set[asyncio.Task[Any]] = set()
_seen: tuple[float, dict[str, list[dict[str, Any]]]] = (-99.0, {})


class Refused(Exception):
    pass


def _folder() -> Path:
    from app.chat_manager import DATA_DIR

    d = DATA_DIR / "udbyder"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


# --- Hvem ---

def _family(provider: str) -> str:
    from app import accounts

    return "ollama" if provider == "ollama" else accounts.family(provider)


def ready() -> list[tuple[str, str]]:
    from app import accounts, ollama_manager

    rows = [(a["id"], str(a.get("name") or a["id"])) for a in accounts.listed() if not accounts.gone(a["id"]) and accounts.logged_in(a["id"])]
    return rows + ([("ollama", "Ollama")] if ollama_manager.connected() else [])


def pick(name: str) -> str:
    rows, want = ready(), name.strip().lower()
    hit = next((i for i, n in rows if want in (i.lower(), n.lower())), None) or next((i for i, _ in rows if _family(i) == FAMILIES.get(want)), None)
    if not hit:
        raise Refused(f"{name} er der ikke logget ind på. Du kan bruge: {', '.join(i for i, _ in rows) or 'ingen lige nu'}")
    return hit


# --- Kør ---

def _write(rid: str, data: dict[str, Any]) -> None:
    path = _folder() / f"{rid}.json"
    tmp = path.with_suffix(".ny")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def begin(chat_id: str, body: "dict[str, Any]") -> str:
    from app.chat_manager import asked_by, load_chat

    chat = load_chat(chat_id) if re.fullmatch(r"[a-f0-9]{6,24}", chat_id) else None
    if not chat or chat.get("deleted"):
        raise Refused("Kommandoen virker kun for en agent, der arbejder i en samtale i hubben")
    if chat.get("part_of") or chat.get("panel_of"):
        raise Refused("Du er selv sat i gang af en anden agent og kan ikke starte flere. Løs opgaven selv")
    prompt, about = str(body.get("prompt") or "").strip(), " ".join(str(body.get("about") or "").split())[:80]
    if not prompt or not about:
        raise Refused('Skriv, hvad den laver, og giv opgaven på stdin: udbyder start gemini "Gennemgår siderne" < opgave.md')
    if len(prompt.encode("utf-8", "replace")) > MAX_STDIN_BYTES:
        raise Refused("Opgaven er for stor (maks. 2 MB)")
    cwd = str(body.get("cwd") or chat.get("cwd") or "")
    if not Path(cwd).is_dir():
        raise Refused(f"Mappen findes ikke: {cwd}")
    plan_mode = bool(body.get("plan") or body.get("mode") == "plan")
    raw_timeout = body.get("timeout")
    timeout_s = 0
    if raw_timeout not in (None, "", 0, "0"):
        try:
            timeout_s = int(raw_timeout)
        except (TypeError, ValueError):
            raise Refused("--timeout skal være et helt antal sekunder (1-86400)") from None
        if not 1 <= timeout_s <= 86400:
            raise Refused("--timeout skal være mellem 1 og 86400 sekunder")
    run_mode = "plan" if plan_mode else (chat.get("mode") or "auto")
    provider, mine = pick(str(body.get("provider") or "")), _side.setdefault(chat_id, [])
    if len(mine) >= MOST:
        raise Refused(f"Der arbejder allerede {MOST}. Vent, til en af dem er færdig")
    tidy()
    rid = secrets.token_hex(6)
    row = {"id": rid, "provider": provider, "about": about, "since": time.time(), "run": "", "guest": asked_by(chat_id)}
    mine.append(row)
    _write(rid, {"state": "run", "chat": chat_id, "owner": os.getpid()})
    task = _tasks[rid] = asyncio.create_task(_run(chat, row, prompt, cwd, str(body.get("model") or ""), str(body.get("effort") or ""), mode=run_mode, timeout_s=timeout_s))
    task.add_done_callback(lambda _: _tasks.pop(rid, None))
    wt = asyncio.create_task(_watch(rid, task))
    _watch_tasks.add(wt)
    wt.add_done_callback(_watch_tasks.discard)
    return rid


async def _watch(rid: str, task: asyncio.Task) -> None:
    """Er den, der bad om hjælpen, væk, er der ingen til at bruge svaret. Så længe den venter, spørger den hvert sekund."""
    while not task.done():
        await asyncio.sleep(2)
        try:
            gone = time.time() - (_folder() / f"{rid}.json").stat().st_mtime > GONE_S
        except OSError:
            gone = True
        if gone:
            task.cancel()
            return


def answer(chat_id: str, rid: str) -> dict[str, Any]:
    """Ligger i en fil, så svaret ikke bliver væk, når hubben opdateres imens."""
    lost = {"state": "done", "ok": False, "text": "", "why": "Hubben blev genstartet, før den var færdig. Start den igen"}
    if not re.fullmatch(r"[0-9a-f]{12}", rid):
        return lost
    path = _folder() / f"{rid}.json"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if d["chat"] != chat_id or (d["state"] == "run" and not _alive(d["owner"])):
            return lost
        if d["state"] == "run":
            os.utime(path)
        return d
    except (OSError, ValueError, KeyError):
        return lost


async def _run(
    parent: dict[str, Any],
    row: dict[str, Any],
    prompt: str,
    cwd: str,
    model: str,
    effort: str,
    mode: str = "",
    timeout_s: int = 0,
) -> None:
    from app import chat_manager as chats

    problem, tmp, text, stopped, timed_out = "", "", "", False, False
    run_mode = mode or parent.get("mode") or "auto"
    who = parent.get("guest") or row["guest"]
    try:
        extra = {"effort": effort} if effort in ("low", "medium", "high", "xhigh", "max") else {}
        tmp = chats.create_chat(title=row["about"], cwd=cwd, provider=row["provider"], model=model or None, mode=run_mode, project_id=parent.get("project_id") or "", **extra)["id"]
        chats.save_changes(tmp, {"no_app": True, "sync_hidden": True, "part_of": parent["id"], "side": True, **({"guest": who} if who else {})})
        row["run"] = tmp

        async def _drive() -> None:
            nonlocal problem
            async for chunk in chats.stream_chat_turn(tmp, prompt, provider=row["provider"], model=model or None, mode=run_mode, cwd=cwd, guest=who, **extra):
                if '"type": "error"' in chunk:
                    problem = str(json.loads(chunk.strip()[5:]).get("message") or "")

        if timeout_s > 0:
            await asyncio.wait_for(_drive(), timeout=timeout_s)
        else:
            await _drive()
    except asyncio.TimeoutError:
        timed_out = timeout_s > 0
        problem = f"Tidsgrænsen på {timeout_s} sekunder blev nået, før den var færdig" if timed_out else "Den svarede ikke"
        if tmp:
            await chats.cancel_and_wait(tmp)
    except asyncio.CancelledError:
        stopped = True
        if tmp:
            await chats.cancel_and_wait(tmp)
    except Exception as exc:
        problem = f"Den kunne ikke startes: {exc}"
    try:
        msg = next((m for m in reversed((chats.load_chat(tmp) or {}).get("messages", [])) if m["role"] == "assistant"), {}) if tmp else {}
        text = str(msg.get("content") or "")
        stopped = stopped or bool(msg.get("stopped"))
        good = bool(text) and not stopped and not timed_out and not msg.get("failed")
        _write(row["id"], {"state": "done", "chat": parent["id"], "ok": good, "text": text,
                           "why": "" if good else problem if timed_out else "Brugeren stoppede den. Start den ikke igen uden at spørge" if stopped else problem or "Den gav ikke noget svar"})
    finally:
        if tmp:
            try:
                chats.delete_chat(tmp)
            except Exception:
                pass
        if row in (mine := _side.get(parent["id"], [])):
            mine.remove(row)
        if not mine:
            _side.pop(parent["id"], None)


def tidy() -> None:
    for path in list(_folder().iterdir()):
        try:
            if time.time() - path.stat().st_mtime > KEEP_S:
                path.unlink(missing_ok=True)
        except OSError:
            continue


# --- Til oversigten ---

def _direct() -> dict[str, list[dict[str, Any]]]:
    """codex, agy og claude, som en agent selv har startet fra sin terminal. Hubbens egne har hubben som forælder."""
    global _seen
    if time.monotonic() - _seen[0] < SCAN_S:
        return _seen[1]
    found: dict[int, dict[str, Any]] = {}
    parents: dict[int, int] = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            cmd = [c.decode("utf-8", "replace") for c in (d / "cmdline").read_bytes().split(b"\0")[:-1]]
            provider, about = _program(cmd)
            if not provider:
                continue
            pid, stat = int(d.name), (d / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
            env = (d / "environ").read_bytes().split(b"\0")
        except (OSError, IndexError, ValueError):
            continue
        chat = next((e[12:].decode("utf-8", "replace") for e in env if e.startswith(b"AI_HUB_CHAT=")), "")
        parents[pid] = int(stat[1])
        if chat:
            found[pid] = {"chat": chat, "provider": provider, "about": about, "pid": pid, "start": stat[19]}
    out: dict[str, list[dict[str, Any]]] = {}
    boot = time.time() - float(Path("/proc/uptime").read_text().split()[0])
    for pid, f in found.items():
        if parents[pid] in parents or _from_hub(pid):  # codex starter sig selv igen under samme navn
            continue
        out.setdefault(f["chat"], []).append({"provider": f["provider"], "about": f["about"], "since": boot + int(f["start"]) / os.sysconf("SC_CLK_TCK"), "task": f"p:{pid}:{f['start']}"})
    _seen = (time.monotonic(), out)
    return out


def _program(cmd: list[str]) -> tuple[str, str]:
    """Hvilken udbyder, og hvad den blev bedt om. Kun når programmet selv kører, ikke når navnet står i en kommando."""
    names = [Path(c).name for c in cmd[:2]]
    at = 1 if names and names[0] in ("node", "nodejs", "bun") else 0
    name, rest = names[at] if len(names) > at else "", cmd[at + 1:]
    if name in ("codex", "codex.js") and rest[:1] == ["exec"]:
        return "codex", _short(rest[-1])
    if name in ("agy", "claude", "grok") and (flag := next((i for i, c in enumerate(rest) if c in ("-p", "--print", "--prompt")), None)) is not None and "stream-json" not in rest and "streaming-messages-json" not in rest:
        return name, _short(rest[flag + 1] if len(rest) > flag + 1 else "")
    return "", ""


def _short(text: str) -> str:
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return "" if line.startswith("-") or not re.search(r"\w+ \w+", line) else line[:70] + ("…" if len(line) > 70 else "")


def end_left(chat_id: str) -> None:
    """Stopper det, agenterne i samtalen har efterladt, fx en kommando i baggrunden. Kendes på samtalens nummer i dens miljø."""
    mark = b"AI_HUB_CHAT=" + chat_id.encode()
    for d in Path("/proc").iterdir():
        try:
            if not d.name.isdigit() or int(d.name) == os.getpid():
                continue
            env = (d / "environ").read_bytes().split(b"\0")
            # tmux er fælles for hele hubben og arver miljøet fra den, der startede det først. Lukkes det, dør ejerens terminaler
            if mark in env and not any(e.startswith(b"TMUX=") for e in env) and not (d / "comm").read_text(errors="replace").startswith("tmux"):
                os.kill(int(d.name), signal.SIGTERM)
        except OSError:
            continue


def _from_hub(pid: int) -> bool:
    """Startet af hubben selv: et svar, der allerede står på listen."""
    try:
        parent = int(Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()[1])
        return b"app.serve" in Path(f"/proc/{parent}/cmdline").read_bytes()
    except (OSError, IndexError, ValueError):
        return True


def rows(chat_id: str) -> list[dict[str, Any]]:
    from app import accounts
    from app.chat_manager import _ACTIVE_RUNS, run_line

    out = []
    for r in list(_side.get(chat_id, ())):
        run = _ACTIVE_RUNS.get(r["run"])
        out.append({"kind": "helper", "other": True, "provider": r["provider"], "name": r["about"], "model": (run or {}).get("used") or (run or {}).get("model") or "",
                    "since": r["since"], "task": f"s:{r['id']}", **(run_line(run) if run else {"say": "Går i gang"})})
    for r in _direct().get(chat_id, ()):
        provider = r["provider"] if r["provider"] == "ollama" else next(iter(accounts.ids(r["provider"])), r["provider"])
        out.append({"kind": "helper", "other": True, "provider": provider, "name": r["about"], "model": "", "since": r["since"], "task": r["task"], "say": "Arbejder"})
    return out


def _kill_direct(pid: int, start_ticks: str) -> bool:
    """Stopper processen (og dens procesgruppe hvis den er leder) og eskalerer til SIGKILL efter kort frist."""
    try:
        if Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()[19] != start_ticks:
            return False
    except (OSError, IndexError):
        return False

    def _send(sig: int) -> bool:
        try:
            pgid = os.getpgid(pid)
            if pgid == pid:
                os.killpg(pgid, sig)
            else:
                os.kill(pid, sig)
            return True
        except OSError:
            return False

    sent = _send(signal.SIGTERM)
    if sent:
        def _escalate() -> None:
            time.sleep(3)
            try:
                cur = Path(f"/proc/{pid}/stat").read_text(errors="replace").rsplit(")", 1)[1].split()
                if cur[0] != "Z" and cur[19] == start_ticks:
                    _send(signal.SIGKILL)
            except (OSError, IndexError):
                pass

        threading.Thread(target=_escalate, daemon=True).start()
    return sent


def stop(chat_id: str, task: str = "") -> bool:
    """Stopper én eller alle. Et program fra terminalen stoppes kun, hvis det stadig er det samme."""
    global _seen
    hit = False
    for r in rows(chat_id):
        if task and r["task"] != task:
            continue
        kind, key, *rest = r["task"].split(":")
        if kind == "s" and (t := _tasks.get(key)):
            hit = t.cancel() or hit
        elif kind == "p" and rest and key.isdigit():
            hit = _kill_direct(int(key), rest[0]) or hit
    _seen = (-99.0, {})
    return hit


# --- Kommandoen ---

def _call(path: str, body: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(f"http://127.0.0.1:{os.environ.get('AI_HUB_PORT', '8560')}{path}", json.dumps(body).encode(), {"Content-Type": "application/json", "X-AI-Hub-Proof": os.environ.get("AI_HUB_PROOF", "")})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30) as res:
            return json.load(res)
    except urllib.error.HTTPError as exc:
        return {"error": "Hubben sagde nej" if exc.code == 403 else "Hubben kender ikke kommandoen"}
    except (OSError, ValueError):
        return {"error": "Der er ikke forbindelse til hubben"}


def _wait(chat: str, rid: str, timeout_s: int = 0) -> int:
    lost = 0
    deadline = (time.monotonic() + timeout_s + 30) if timeout_s > 0 else 0.0
    while True:
        if deadline and time.monotonic() > deadline:
            print(f"Fejl: Tidsgrænsen på {timeout_s} sek. blev nået.", file=sys.stderr)
            return 1
        time.sleep(1)
        d = _call("/api/udbyder", {"chat": chat, "cmd": "answer", "id": rid})
        if "error" in d:  # en opdatering af hubben kan afbryde et enkelt kald
            lost += 1
            if lost > 60:
                print(f"Fejl: {d['error']}", file=sys.stderr)
                return 1
            continue
        lost = 0
        if d["state"] == "done":
            if d["text"]:
                print(d["text"])
            if not d["ok"]:
                print(f"Fejl: {d['why']}", file=sys.stderr)
            return 0 if d["ok"] else 1


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    chat = os.environ.get("AI_HUB_CHAT", "").strip()
    if argv[0] == "list":
        d = _call("/api/udbyder", {"chat": chat, "cmd": "list"})
        print(d.get("error") or "\n".join(f"{i}\t{n}" for i, n in d["rows"]) or "Der er ikke logget ind på nogen")
        return 1 if "error" in d else 0
    if argv[0] != "start" or len(argv) < 3:
        print("Fejl: Kommandoen er ikke skrevet rigtigt. Se udbyder help", file=sys.stderr)
        return 1
    given = {"--mappe": "cwd", "--model": "model", "--indsats": "effort", "--timeout": "timeout"}
    body: dict[str, Any] = {"chat": chat, "cmd": "start", "provider": argv[1], "about": argv[2], "cwd": os.getcwd()}
    timeout_s = 0
    rest = argv[3:]
    while rest:
        if rest[0] == "--plan":
            body["plan"] = True
            body["mode"] = "plan"
            rest = rest[1:]
            continue
        if rest[0] not in given or len(rest) < 2:
            print(f"Fejl: Kender ikke {rest[0]}. Se udbyder help", file=sys.stderr)
            return 1
        val = rest[1]
        if rest[0] == "--mappe":
            body[given[rest[0]]] = os.path.abspath(val)
        elif rest[0] == "--timeout":
            try:
                timeout_s = int(val)
            except ValueError:
                print("Fejl: --timeout skal være et helt antal sekunder (1-86400).", file=sys.stderr)
                return 1
            if not 1 <= timeout_s <= 86400:
                print("Fejl: --timeout skal være mellem 1 og 86400 sekunder.", file=sys.stderr)
                return 1
            body["timeout"] = timeout_s
        else:
            body[given[rest[0]]] = val
        rest = rest[2:]
    if sys.stdin.isatty():
        print('Fejl: Giv opgaven på stdin: udbyder start gemini "Gennemgår siderne" < opgave.md', file=sys.stderr)
        return 1
    raw = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
    if len(raw) > MAX_STDIN_BYTES:
        print("Fejl: Opgaven er større end 2 MB.", file=sys.stderr)
        return 1
    body["prompt"] = raw.decode("utf-8", "replace")
    d = _call("/api/udbyder", body)
    if "error" in d:
        print(f"Fejl: {d['error']}", file=sys.stderr)
        return 1
    return _wait(chat, d["id"], timeout_s=timeout_s)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
