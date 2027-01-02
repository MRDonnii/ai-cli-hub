"""Maskiner og Docker-containere, som hubben og dens agenter kan arbejde på.

Maskinerne står i DATA_DIR/machines.json:
[{"id": "server", "name": "Server", "ssh": "root@192.0.2.10", "docker": true, "note": "", "appdata": "/mnt/appdata"}]
Valgfrit: "port", "os" (linux/macos/windows/other), "sudo", "password" (koden ligger i DATA_DIR/machine-secrets/<id>)
og "kind": "local" uden "ssh" for den server, hubben selv kører på. "kind": "unraid" og "kind": "fleetdeck" har "url", og nøglen ligger i machine-secrets.
Adgangen er normalt SSH-nøglen i hubbens hjemmemappe. En kode står aldrig i en kommandolinje, en log eller en fejltekst.
"""
from __future__ import annotations

import base64
import fcntl
import json
import os
import posixpath
import re
import secrets
import shlex
import signal
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

from app import filer, fleetdeck, unraid

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
MACHINES_FILE = DATA_DIR / "machines.json"
SECRETS_DIR = DATA_DIR / "machine-secrets"
KEY_FILE = HOME / ".ssh" / "id_ed25519"
KNOWN_HOSTS = HOME / ".ssh" / "known_hosts"
DOCKER_SOCK = Path("/var/run/docker.sock")
SELF_CONTAINER = os.environ.get("AI_HUB_CONTAINER_NAME", "AI-CLI-Hub")
HELPER_LABEL = "dk.aihub.helper"
ACTIONS = ("start", "stop", "restart")
SKILL_ID = "servere"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}$")
# \Z og ikke $, for $ godtager et linjeskift til sidst.
_USER_RE = re.compile(r"[^\W][\w.+@ \\-]{0,63}(?<![ \\])\Z")
_HOST_RE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,252}[A-Za-z0-9])?\Z")
_IPV6_RE = re.compile(r"[0-9a-fA-F:]*:[0-9a-fA-F:.]*(%[A-Za-z0-9._-]{1,15})?\Z")
# ssh sender sproget med. Hubbens eget findes sjældent på den anden maskine og giver så en advarsel i hver kommando.
SSH_ENV = ["env", "-u", "LC_ALL", "LANG=C.UTF-8"]
_SSH_MUX = ["-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/aihub-ssh-%C", "-o", "ControlPersist=120"]
# Docker ligger uden for den korte PATH, som SSH giver, på bl.a. macOS og Synology.
_DOCKER_PATH = "PATH=$PATH:/usr/local/bin:/opt/homebrew/bin; export PATH; "
_SHELL = "command -v bash >/dev/null && exec bash -l || exec sh -l"
_sync_lock = threading.Lock()


class MachineError(RuntimeError):
    """En fejl, som siden kan handle på ud fra `code`."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# --- Listen ---

edit_json = filer.edit


def _split(ssh: str) -> tuple[str, str]:
    user, _, host = str(ssh).rpartition("@")
    return user, host


def _valid_target(user: str, host: str) -> bool:
    return bool(_USER_RE.match(user) and (_HOST_RE.match(host) or _IPV6_RE.match(host)))


def _valid(m: Any) -> bool:
    if not isinstance(m, dict) or not _ID_RE.match(str(m.get("id") or "")):
        return False
    if m.get("kind") in ("unraid", "fleetdeck"):
        return str(m.get("url") or "").startswith(("http://", "https://"))
    return m.get("kind") == "local" or _valid_target(*_split(m.get("ssh", "")))


def _load() -> list[dict[str, Any]]:
    try:
        items = json.loads(MACHINES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [{**m, "name": m.get("name") or m["id"]} for m in items if _valid(m)] if isinstance(items, list) else []


def _get(mid: str) -> dict[str, Any]:
    for m in _load():
        if m["id"] == mid:
            return m
    raise KeyError(mid)


def is_local(machine: dict[str, Any]) -> bool:
    return machine.get("kind") == "local"


def is_unraid(machine: dict[str, Any]) -> bool:
    """Styres gennem Unraids API med en nøgle. Der er ingen kommandolinje på den."""
    return machine.get("kind") == "unraid"


def is_fleetdeck(machine: dict[str, Any]) -> bool:
    """Styres gennem FleetDecks API med en nøgle. Kører kommandoer på tilsluttede maskiner."""
    return machine.get("kind") == "fleetdeck"


def local_available() -> bool:
    return DOCKER_SOCK.is_socket()


# --- Fælles kørsel ---

def _ssh_args(machine: dict[str, Any], program: str = "ssh", *, password: bool = False, strict: str = "yes", mux: bool = False) -> list[str]:
    """Program og valg op til selve adressen. `password`: koden kommer fra miljøvariablen SSHPASS."""
    opts = ["-o", "ConnectTimeout=5", "-o", f"StrictHostKeyChecking={strict}", "-o", "LogLevel=ERROR",
            "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]
    prefix: list[str] = []
    if password or machine.get("password"):
        prefix = ["sshpass", "-e"] if password else ["sshpass", "-f", str(SECRETS_DIR / machine["id"])]
        opts += ["-o", "BatchMode=no", "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1",
                 "-o", "PreferredAuthentications=password,keyboard-interactive"]
    else:
        opts += ["-o", "BatchMode=yes"]
    if machine.get("port"):
        opts += ["-P" if program == "scp" else "-p", str(int(machine["port"]))]
    return [*SSH_ENV, *prefix, program, *opts, *(_SSH_MUX if mux else [])]


def _own_container_id() -> str:
    """Hubbens eget container-id. /etc/hostname kan være skiftet ud med --hostname, så mount-tabellen spørges først."""
    try:
        for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            found = re.search(r"/containers/([0-9a-f]{64})/", parts[3])
            if found and parts[4] in ("/etc/hostname", "/etc/hosts", "/etc/resolv.conf"):
                return found.group(1)
        name = Path("/etc/hostname").read_text(encoding="utf-8").strip()
        return name if re.fullmatch(r"[0-9a-f]{12}", name) else ""
    except (OSError, IndexError):
        return ""


@lru_cache(maxsize=1)
def _own_image() -> str:
    cid = _own_container_id()
    proc = subprocess.run(["sudo", "-n", "docker", "inspect", "--type", "container", "--format", "{{.Image}}", cid or SELF_CONTAINER],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        raise RuntimeError("Hubben kan ikke finde sin egen container i Docker, så den kan ikke nå selve serveren")
    return proc.stdout.strip()


def argv(machine: dict[str, Any], command: str = "", *, docker: bool = False, tty: bool = False, mux: bool = False,
         raw: bool = False, password: bool = False, strict: str = "yes") -> list[str]:
    """Argumentlisten, der kører `command` på en maskine, uanset hvilken slags den er. Tom `command` åbner en skal.

    `docker`: kommandoen handler kun om Docker. `raw`: uden sudo, præcis som brugeren selv.
    """
    if docker:
        command = _DOCKER_PATH + command
    if is_unraid(machine):
        raise RuntimeError(f"{machine['name']} styres med en nøgle og har ingen kommandolinje")
    if is_fleetdeck(machine):
        raise RuntimeError(f"{machine['name']} styres gennem FleetDeck. Brug: maskine {machine['id']} koer <maskine> \"<kommando>\"")
    if is_local(machine):
        if docker:
            return ["sudo", "-n", "sh", "-c", command]
        env = ["HOME=/root", "USER=root", "LOGNAME=root", "LANG=C.UTF-8", "TERM=xterm-256color",
               "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]
        return ["sudo", "-n", "docker", "run", "--rm", "-it" if tty else "-i", "--label", f"{HELPER_LABEL}={_own_container_id() if tty else ''}", "--log-driver", "none",
                "--privileged", "--pid=host", "--network=host", "--entrypoint", "nsenter", _own_image(),
                "-t", "1", "-m", "-u", "-n", "-i", "--", "env", "-i", *env, "sh", "-c", command or f"cd; {_SHELL}"]
    if command and not raw:
        if machine.get("os") == "windows":  # standardskallen kan være både cmd og PowerShell
            command = _powershell(command)
        elif machine.get("sudo"):
            command = "sudo -n sh -c " + shlex.quote(command)
        elif docker:
            command = "sh -c " + shlex.quote(command)
    return [*_ssh_args(machine, password=password, strict=strict, mux=mux), *(["-t"] if tty else []), machine["ssh"], *([command] if command else [])]


def close_old_terminals() -> None:
    """Bliver hubben genstartet, mens der er en terminal til serveren, lever terminalens container videre. Den fjernes ved næste start."""
    if not local_available() or not any(map(is_local, _load())):
        return
    ps = "docker ps --no-trunc --format"
    script = (f"running=$({ps} '{{{{.ID}}}}'); {ps} '{{{{.ID}}}} {{{{.Label \"{HELPER_LABEL}\"}}}}' --filter label={HELPER_LABEL} | while read -r id hub; do "
              f"[ -n \"$hub\" ] || continue; [ \"$hub\" != {_own_container_id() or '-'} ] && echo \"$running\" | grep -q \"^$hub\" && continue; docker rm -f \"$id\"; done")
    subprocess.run(["sudo", "-n", "sh", "-c", script], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)


def kill_session(pid: int, sig: int = signal.SIGTERM) -> None:
    """Stopper en proces med alt, den har startet. Den skal være startet med start_new_session=True.

    Kommandoer til den lokale Docker kører som root i deres egen gruppe, så her skal sudo og hele sessionen til.
    """
    subprocess.run(["sudo", "-n", "pkill", f"-{int(sig)}", "-s", str(pid)], stdin=subprocess.DEVNULL, capture_output=True)


def stop_process(proc: subprocess.Popen) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        kill_session(proc.pid, sig)
        try:
            proc.wait(3)
            return
        except subprocess.TimeoutExpired:
            continue


def _connect_error(machine: dict[str, Any], code: int, err: str, password: bool) -> MachineError | None:
    """Oversætter ssh's egne fejl. None betyder, at forbindelsen virkede, og at det var kommandoen, der fejlede."""
    wrong_password = password and code == 5 and not err  # sådan siger sshpass, at koden blev afvist
    if is_local(machine) or not (code == 255 or wrong_password):
        return None
    name = machine["name"]
    if "IDENTIFICATION HAS CHANGED" in err:
        return MachineError("host_changed", f"{name} viser en anden nøgle end sidst. Det sker, når den er installeret forfra. Godkend den kun, hvis du ved hvorfor.")
    if "Host key verification failed" in err or "host key is known" in err:
        return MachineError("host_changed", f"Hubben har ikke godkendt nøglen fra {name} endnu.")
    if "Permission denied" in err or "authentication failures" in err or wrong_password:
        return MachineError("auth", f"{name} lukker ikke hubben ind. Giv den adgang igen på siden Maskiner.")
    if "Could not resolve" in err:
        return MachineError("offline", f"Adressen til {name} findes ikke")
    if "refused" in err:
        return MachineError("offline", f"{name} tager ikke imod SSH på den port. Er SSH slået til?")
    if err.startswith("ssh: connect") or "timed out" in err or "No route" in err or "closed by" in err or "reset by" in err or not err:
        return MachineError("offline", f"{name} svarer ikke. Er den tændt og på nettet?")
    return MachineError("offline", err[-400:])


def _exec(machine: dict[str, Any], command: str, *, data: bytes = b"", timeout: int = 20, secret: str = "", **how: Any) -> tuple[int, bytes, str]:
    env = {**os.environ, "SSHPASS": secret} if secret else None
    proc = subprocess.Popen(argv(machine, command, password=bool(secret), **how), env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = proc.communicate(data, timeout)
    except subprocess.TimeoutExpired:
        stop_process(proc)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            pipe.close()
        raise MachineError("offline", f"{machine['name']} svarede ikke inden for {timeout} sekunder")
    text = err.decode("utf-8", "replace").strip()
    failed = _connect_error(machine, proc.returncode, text, bool(secret or machine.get("password")))
    if failed:
        failed.methods = (re.findall(r"Permission denied \(([^)]*)\)", text) or [""])[-1]
        raise failed
    return proc.returncode, out, text


def run(machine: dict[str, Any], command: str, **how: Any) -> bytes:
    """Kører en kommando og giver uddata. Fejler den, bliver det en RuntimeError med dens egen fejltekst."""
    code, out, err = _exec(machine, command, **how)
    if code != 0:
        raise RuntimeError((err or out.decode("utf-8", "replace").strip())[-500:] or f"Kommandoen fejlede på {machine['name']}")
    return out


def _docker(machine: dict[str, Any], command: str, timeout: int = 20) -> str:
    return run(machine, command, docker=True, timeout=timeout).decode("utf-8", "replace")


def _powershell(script: str) -> str:
    """Virker ens, om standardskallen er cmd eller PowerShell.

    Ingen dobbelte anførselstegn: ældre Windows smider dem væk. `--%` får PowerShell til at sende resten uændret videre,
    og cmd springer det over. -EncodedCommand dur ikke: så bliver fejltekster til XML.
    """
    script = "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script
    script += "\n$ok = $?; if ($LASTEXITCODE) { exit $LASTEXITCODE }; if (-not $ok) { exit 1 }"
    code = base64.b64encode(script.encode()).decode()
    return ("cmd --% /c powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "
            f"iex([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{code}')))\nexit $LASTEXITCODE")


# --- Overblik ---

_PROBE = {
    "linux": "echo load=$(cut -d' ' -f1-3 /proc/loadavg); echo up=$(cut -d' ' -f1 /proc/uptime); "
             "awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}END{printf \"mem=%.1f / %.1f GB\\n\",(t-a)/1048576,t/1048576}' /proc/meminfo",
    "macos": "echo load=$(sysctl -n vm.loadavg | tr -d '{}'); echo up=$(( $(date +%s) - $(sysctl -n kern.boottime | sed 's/^{ sec = \\([0-9]*\\).*/\\1/') )); "
             "vm_stat | awk -v t=$(sysctl -n hw.memsize) '/page size of/{p=$8}/Pages (free|inactive|speculative)/{f+=$NF}END{printf \"mem=%.1f / %.1f GB\\n\",(t-f*p)/1073741824,t/1073741824}'",
    "windows": _powershell("$o = Get-CimInstance Win32_OperatingSystem; $c = [Globalization.CultureInfo]::InvariantCulture; "
                           "'up=' + [int]((Get-Date) - $o.LastBootUpTime).TotalSeconds; "
                           "'mem=' + [string]::Format($c, '{0:0.0} / {1:0.0} GB', ($o.TotalVisibleMemorySize - $o.FreePhysicalMemory) / 1MB, $o.TotalVisibleMemorySize / 1MB)"),
    "other": "echo ok",
}


def _public(machine: dict[str, Any]) -> dict[str, Any]:
    kind = machine["kind"] if machine.get("kind") in ("local", "unraid", "fleetdeck") else "ssh"
    return {"id": machine["id"], "name": machine["name"], "kind": kind, "ssh": machine.get("ssh", ""), "url": machine.get("url", ""),
            "containers": bool(machine.get("docker")) or kind == "unraid",
            "port": int(machine.get("port") or 22), "os": machine.get("os") or "linux", "docker": bool(machine.get("docker")),
            "sudo": bool(machine.get("sudo")), "password": bool(machine.get("password")), "note": machine.get("note", "")}


def _probe(machine: dict[str, Any]) -> dict[str, Any]:
    info = {**_public(machine), "online": False, "error": "", "error_code": "", "load": "", "uptime_hours": None, "mem": ""}
    try:
        if is_unraid(machine):
            return {**info, **unraid.probe(machine), "online": True}
        if is_fleetdeck(machine):
            return {**info, **fleetdeck.probe(machine), "online": True}
        if is_local(machine):
            # /proc er serverens egen, også inde i hubben, så her er der ikke brug for en ekstra container.
            out = _docker(machine, "docker version --format ok >/dev/null || exit 1; " + _PROBE["linux"], 10)
        else:
            script = _PROBE.get(info["os"], _PROBE["other"])
            code, raw_out, err_text = _exec(machine, script if info["os"] == "windows" else "sh -c " + shlex.quote(script), raw=True, mux=True, timeout=12)
            if code != 0:
                raise RuntimeError(err_text[-400:] or f"{machine['name']} svarede med fejl (kode {code})")
            out = raw_out.decode("utf-8", "replace")
        info["online"] = True
        facts = dict(line.strip().split("=", 1) for line in out.splitlines() if "=" in line)
        info.update(load=facts.get("load", "").strip(), mem=facts.get("mem", ""))
        info["uptime_hours"] = round(float(facts["up"]) / 3600) if facts.get("up") else None
    except (RuntimeError, OSError, ValueError) as exc:
        if not info["online"]:
            info.update(error="Docker svarer ikke på serveren" if is_local(machine) else str(exc), error_code=getattr(exc, "code", "offline"))
    return info


def list_machines() -> list[dict[str, Any]]:
    machines = _load()
    if not machines:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(machines))) as pool:
        return list(pool.map(_probe, machines))


def overview() -> dict[str, Any]:
    return {"machines": list_machines(), "local": {"available": local_available(), "added": any(map(is_local, _load()))}}


# --- Tilføj, ret og fjern ---

def _key_body() -> str:
    """Hubbens offentlige nøgle uden kommentar. Laves, hvis den mangler."""
    pub = KEY_FILE.with_name(KEY_FILE.name + ".pub")
    KEY_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(KEY_FILE.parent / ".aihub.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not KEY_FILE.exists():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "ai-cli-hub", "-f", str(KEY_FILE)],
                           stdin=subprocess.DEVNULL, check=True, capture_output=True)
        if not pub.exists():
            out = subprocess.run(["ssh-keygen", "-y", "-P", "", "-f", str(KEY_FILE)], stdin=subprocess.DEVNULL, capture_output=True, text=True)
            if out.returncode != 0:
                raise RuntimeError("Hubbens SSH-nøgle kan ikke læses. Er den låst med en kode?")
            pub.write_text(out.stdout, encoding="utf-8")
    return " ".join(pub.read_text(encoding="utf-8").split()[:2])


def public_key() -> dict[str, str]:
    key = f"{_key_body()} ai-cli-hub"
    return {"public_key": key, "command": _install_script("linux"), "command_windows": _install_script("windows", by_hand=True)}


def _install_script(system: str, by_hand: bool = False) -> str:
    body = _key_body()
    if system == "windows":
        # I et almindeligt vindue ligner en administrator en almindelig bruger, og så ville nøglen havne i den forkerte fil.
        guard = """if (-not $admin -and ((whoami /groups) -match 'S-1-5-32-544')) {
  Write-Host 'Højreklik på PowerShell, vælg Kør som administrator, og sæt linjen ind igen.'; exit 1 }""" if by_hand else ""
        done = "if (-not $LASTEXITCODE) { Write-Host 'Færdig. Gå tilbage til hubben, og tryk Prøv igen.' }" if by_hand else ""
        line = _powershell(f"""$ErrorActionPreference = 'Stop'; $k = '{body}'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
{guard}
$f = if ($admin) {{ "$env:ProgramData\\ssh\\administrators_authorized_keys" }} else {{ "$env:USERPROFILE\\.ssh\\authorized_keys" }}
New-Item -Force -ItemType Directory (Split-Path $f) | Out-Null
$old = if (Test-Path $f) {{ [IO.File]::ReadAllText($f) }} else {{ '' }}
if (-not $old.Contains($k)) {{
  if ($old -and -not $old.EndsWith("`n")) {{ $old += "`r`n" }}
  [IO.File]::WriteAllText($f, $old + $k + " ai-cli-hub`r`n")
}}
if ($admin) {{ icacls $f /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null }}
{done}""")
        return line.split("\nexit")[0] if by_hand else line  # "exit" ville lukke brugerens eget vindue
    # chmod må gerne fejle: på nogle maskiner (f.eks. Unraid) ligger mappen på en USB-nøgle uden rettigheder.
    return "sh -c " + shlex.quote(
        f"umask 077; f=$HOME/.ssh/authorized_keys; mkdir -p \"$HOME/.ssh\" && touch \"$f\" || exit 1; chmod 700 \"$HOME/.ssh\"; chmod 600 \"$f\"; "
        f"grep -q '^{body}' \"$f\" && exit 0; [ -s \"$f\" ] && [ -n \"$(tail -c 1 \"$f\")\" ] && echo >> \"$f\"; echo '{body} ai-cli-hub' >> \"$f\"")


def _revoke_script(system: str) -> str:
    body = _key_body()
    if system == "windows":
        return _powershell(f"""$ErrorActionPreference = 'Stop'; $k = '{body}'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
foreach ($f in "$env:ProgramData\\ssh\\administrators_authorized_keys", "$env:USERPROFILE\\.ssh\\authorized_keys") {{
  if (-not [IO.File]::Exists($f)) {{ continue }}
  if (-not $admin -and $f -like '*administrators*') {{ continue }}
  $old = [IO.File]::ReadAllLines($f)
  if ($old -match [regex]::Escape($k)) {{ [IO.File]::WriteAllLines($f, [string[]]@($old | Where-Object {{ -not $_.Contains($k) }})) }}
}}
exit 0""")
    return "sh -c " + shlex.quote(
        f"umask 077; f=$HOME/.ssh/authorized_keys; [ -f \"$f\" ] || exit 0; grep -qF '{body}' \"$f\"; r=$?; [ $r = 1 ] && exit 0; "
        "[ $r = 0 ] || { echo 'Filen med nøgler kan ikke læses' >&2; exit 1; }; "
        f"grep -vF '{body}' \"$f\" > \"$f.aihub\"; [ $? -le 1 ] && cat \"$f.aihub\" > \"$f\" && ! grep -qF '{body}' \"$f\"; r=$?; rm -f \"$f.aihub\"; exit $r")


_DETECT = (_DOCKER_PATH + "echo os=$(uname -s); echo host=$(hostname 2>/dev/null || uname -n); "
           "docker version --format ok >/dev/null 2>&1 && echo docker=1; "
           "[ \"$(id -u)\" = 0 ] || { sudo -n true >/dev/null 2>&1 && echo sudo=1 && "
           f"sudo -n sh -c '{_DOCKER_PATH}docker version --format ok' >/dev/null 2>&1 && echo sudodocker=1; }}; exit 0")


def _detect(machine: dict[str, Any], **how: Any) -> dict[str, Any]:
    out = _exec(machine, "sh -c " + shlex.quote(_DETECT), raw=True, timeout=30, **how)[1].decode("utf-8", "replace")
    facts = dict(line.strip().split("=", 1) for line in out.splitlines() if "=" in line)
    how.pop("strict", None)
    system = {"Linux": "linux", "Darwin": "macos"}.get(facts.get("os", ""), "other")
    if not facts.get("os") or re.match(r"MINGW|MSYS|CYGWIN|Windows", facts["os"]):
        code, out, _ = _exec(machine, _powershell("$env:COMPUTERNAME"), raw=True, timeout=30, **how)
        return {"os": "windows" if code == 0 else "other", "host": out.decode("utf-8", "replace").strip() if code == 0 else "", "docker": False, "sudo": False}
    direct, sudo, via_sudo = (facts.get(k) == "1" for k in ("docker", "sudo", "sudodocker"))
    # Virker Docker kun uden sudo, er det brugerens egen Docker, og så skal kommandoerne køre som brugeren.
    return {"os": system, "host": facts.get("host", ""), "docker": direct or via_sudo, "sudo": sudo and (via_sudo or not direct)}


def _clean(text: Any, limit: int) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())[:limit].strip()


def _same_machine(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Samme adresse, port og bruger. Store og små bogstaver betyder noget i brugernavne, men ikke i adresser."""
    if is_local(a) or is_local(b):
        return is_local(a) and is_local(b)
    if is_unraid(a) or is_unraid(b):
        return is_unraid(a) and is_unraid(b) and a["url"] == b["url"]
    if is_fleetdeck(a) or is_fleetdeck(b):
        return is_fleetdeck(a) and is_fleetdeck(b) and a["url"] == b["url"]
    (user, host), (user2, host2) = _split(a.get("ssh", "")), _split(b.get("ssh", ""))
    return user == user2 and host.lower() == host2.lower() and int(a.get("port") or 22) == int(b.get("port") or 22)


def _save_machine(machine: dict[str, Any], secret: str = "") -> dict[str, Any]:
    """Gemmer en ny maskine. Findes adressen i forvejen, opdateres den i stedet for at stå der to gange."""
    same = lambda m: _same_machine(m, machine)
    new = SECRETS_DIR / f".{secrets.token_hex(8)}.ny"
    if secret:  # skrives først, så en fuld disk ikke koster den gamle kode
        SECRETS_DIR.mkdir(mode=0o700, exist_ok=True)
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(secret + "\n")
    try:
        machine = _put_machine(machine, same)
    except BaseException:
        new.unlink(missing_ok=True)
        raise
    path = SECRETS_DIR / machine["id"]
    if secret:
        new.replace(path)
    else:
        path.unlink(missing_ok=True)
    sync_skills()
    return _public(machine)


def _put_machine(machine: dict[str, Any], same: Any) -> dict[str, Any]:
    with edit_json(MACHINES_FILE, []) as items:
        old = next((m for m in items if _valid(m) and same(m)), None)
        if old:
            for key in ("sudo", "password"):
                old.pop(key, None)
            old.update({k: v for k, v in machine.items() if v not in ("", None) or k not in ("name", "note")})
            machine = old
        else:
            plain = machine["name"].lower().replace("æ", "ae").replace("ø", "oe").replace("å", "aa")
            base = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:32].strip("-") or "maskine"
            taken = {str(m.get("id")) for m in items if isinstance(m, dict)} | {"kopier"}  # også en kommando i `maskine`
            mid = next(i for i in (base if n == 1 else f"{base}-{n}" for n in range(1, len(taken) + 3)) if i not in taken)
            machine = {"id": mid, **machine}
            items.append(machine)
    return machine


def add_machine(spec: dict[str, Any]) -> dict[str, Any]:
    name, note = _clean(spec.get("name"), 60), _clean(spec.get("note"), 300)
    if spec.get("kind") == "local":
        if not local_available():
            raise ValueError("Hubben har ikke fået adgang til serverens Docker")
        machine = {"name": name, "kind": "local", "docker": True, "note": note, "os": "linux"}
        host = _docker({**machine, "name": "Serveren"}, "docker info --format '{{.Name}}'").strip()
        return _save_machine({**machine, "name": name or _clean(host, 60) or "Denne server"} if not any(map(is_local, _load())) else machine)

    if spec.get("kind") == "unraid":
        url, key = unraid.clean_url(spec.get("url")), str(spec.get("api_key") or "").strip()
        if not key or not key.isascii() or any(c.isspace() for c in key) or len(key) > 500:
            raise ValueError("Skriv API-nøglen fra Unraid")
        host = unraid.detect(url, key)
        machine = {"name": name, "kind": "unraid", "url": url, "docker": False, "note": note, "os": "unraid"}
        known = any(_same_machine(m, machine) for m in _load())
        return _save_machine({**machine, "name": name or ("" if known else _clean(host, 60) or "Unraid")}, key)

    if spec.get("kind") == "fleetdeck":
        url, key = fleetdeck.clean_url(spec.get("url")), str(spec.get("api_key") or "").strip()
        if not key or not key.isascii() or any(c.isspace() for c in key) or len(key) > 500:
            raise ValueError("Skriv API-nøglen fra FleetDeck")
        info = fleetdeck.detect(url, key)
        fleet_names = [_clean(x["name"], 60) for x in info["machines"] if _clean(x["name"], 60)][:50]
        machine = {"name": name, "kind": "fleetdeck", "url": url, "docker": False, "note": note, "os": "fleetdeck", "fleet_names": fleet_names}
        known = any(_same_machine(m, machine) for m in _load())
        return _save_machine({**machine, "name": name or ("" if known else "FleetDeck")}, key)

    host, user = str(spec.get("host") or "").strip(), str(spec.get("user") or "").strip()
    if "@" in host and not user:
        user, host = _split(host)
    host = host.strip("[]")
    if not _HOST_RE.match(host) and not _IPV6_RE.match(host):
        raise ValueError("Skriv en IP-adresse eller et navn på nettet, f.eks. 192.168.1.50")
    if not _valid_target(user, host):
        raise ValueError("Skriv den bruger, du logger ind med på maskinen")
    port = int(spec.get("port") or 22)
    if not 1 <= port <= 65535:
        raise ValueError("Porten skal være mellem 1 og 65535")
    password = str(spec.get("password") or "")
    if re.search(r"[\0\r\n]", password) or len(password) > 500:
        raise ValueError("Koden må ikke indeholde linjeskift")

    machine: dict[str, Any] = {"id": "", "name": name or host, "ssh": f"{user}@{host}"} | ({"port": port} if port != 22 else {})
    command = public_key()
    if spec.get("trust"):
        _forget_host(machine)
    secret = ""
    try:
        facts = _detect(machine, strict="accept-new")
    except MachineError as exc:
        if exc.code != "auth":
            raise
        if not password:
            raise _need("key_needed", "Hubben har ikke adgang endnu. Skriv koden, eller sæt linjen ind på maskinen og prøv igen.", command)
        try:
            facts = _detect(machine, secret=password)
        except MachineError as exc:
            if exc.code != "auth":
                raise
            if exc.methods and not re.search("password|keyboard", exc.methods):
                raise _need("key_needed", "Maskinen tager ikke imod kode. Sæt linjen ind på maskinen, og prøv igen.", command)
            root = " Mange maskiner tager ikke imod kode for root." if user == "root" else ""
            raise _need("password_wrong", f"Brugeren eller koden er forkert.{root}", command)
        try:
            run(machine, _install_script(facts["os"]), raw=True, secret=password, timeout=40)
            run(machine, "exit 0", raw=True)
        except RuntimeError:
            if not spec.get("store_password"):
                raise _need("password_only", "Koden virker, men maskinen tager ikke imod hubbens nøgle. Må koden gemmes i hubben?", command)
            secret = password
    machine.pop("id")
    machine |= {"name": name or (_clean(facts["host"], 60) or host), "docker": facts["docker"], "note": note, "os": facts["os"]}
    known = any(_same_machine(m, machine) for m in _load())
    if known and not name:
        machine["name"] = ""
    machine |= {k: True for k, on in (("sudo", facts["sudo"]), ("password", bool(secret))) if on}
    return _save_machine(machine, secret)


def _need(code: str, message: str, command: dict[str, str]) -> MachineError:
    exc = MachineError(code, message)
    exc.command = {k: command[k] for k in ("command", "command_windows")}
    return exc


def update_machine(mid: str, name: str | None, note: str | None) -> dict[str, Any]:
    _get(mid)
    with edit_json(MACHINES_FILE, []) as items:
        machine = next((m for m in items if _valid(m) and m["id"] == mid), None)
        if not machine:
            raise KeyError(mid)
        if name is not None:
            if not _clean(name, 60):
                raise ValueError("Skriv et navn")
            machine["name"] = _clean(name, 60)
        if note is not None:
            machine["note"] = _clean(note, 300)
    sync_skills()
    return _public({"name": mid, **machine})


def _close_mux(machine: dict[str, Any]) -> None:
    if not machine.get("ssh"):
        return
    subprocess.run(["ssh", *_SSH_MUX, *(["-p", str(machine["port"])] if machine.get("port") else []), "-O", "exit", machine["ssh"]],
                   stdin=subprocess.DEVNULL, capture_output=True, timeout=10)


def _forget_host(machine: dict[str, Any]) -> None:
    _close_mux(machine)
    host = _split(machine["ssh"])[1]
    if KNOWN_HOSTS.exists():
        subprocess.run(["ssh-keygen", "-R", f"[{host}]:{machine['port']}" if machine.get("port") else host, "-f", str(KNOWN_HOSTS)],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=10)


def trust_machine(mid: str) -> dict[str, Any]:
    """Godkender den nøgle, maskinen viser nu."""
    machine = _get(mid)
    if not is_local(machine) and not is_unraid(machine) and not is_fleetdeck(machine):
        _forget_host(machine)
        try:
            _exec(machine, "exit 0", raw=True, strict="accept-new")
        except MachineError as exc:
            if exc.code != "auth":  # nøglen er godkendt, selv om hubben mangler adgang bagefter
                raise
    return _probe(machine)


def remove_machine(mid: str, revoke: bool = False) -> None:
    from app import container_looks, vms

    machine = _get(mid)
    vms.check_idle(mid)
    if revoke and not is_local(machine) and not is_unraid(machine) and not is_fleetdeck(machine):
        try:
            run(machine, _revoke_script(machine.get("os") or "linux"), raw=True, timeout=30)
        except RuntimeError as exc:
            raise RuntimeError(f"Hubbens adgang kunne ikke fjernes på maskinen, så den står her stadig. {exc}")
    with edit_json(MACHINES_FILE, []) as items:
        # Er den fjernet i mellemtiden, og en anden har fået dens plads, skal den nye blive.
        gone = [m for m in items if isinstance(m, dict) and m.get("id") == mid and _same_machine(m, machine)]
        items[:] = [m for m in items if m not in gone]
        if gone:
            (SECRETS_DIR / mid).unlink(missing_ok=True)
            vms.forget_machine(mid)
            container_looks.forget_machine(mid)
    if not is_local(machine):
        _close_mux(machine)
    sync_skills()


# --- Containere ---

def _container_name(name: str) -> str:
    if not _NAME_RE.match(name or "") or name.endswith("\n"):
        raise ValueError("Ugyldigt containernavn")
    return name


def list_containers(mid: str) -> list[dict[str, Any]]:
    machine = _get(mid)
    if is_unraid(machine):
        return sorted(unraid.containers(machine), key=lambda c: (c["state"] != "running", c["name"].lower()))
    if not machine.get("docker"):
        return []
    own = _own_container_id()
    items = []
    for line in _docker(machine, "docker ps -a --no-trunc --format '{{json .}}'").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if HELPER_LABEL in str(row.get("Labels", "")):
            continue
        items.append({"name": row.get("Names", ""), "image": row.get("Image", ""), "state": row.get("State", ""), "status": row.get("Status", ""),
                      "self": row.get("Names") == SELF_CONTAINER or bool(own and str(row.get("ID", "")).startswith(own))})
    return sorted(items, key=lambda c: (c["state"] != "running", c["name"].lower()))


def container_logs(mid: str, name: str, tail: int = 200) -> str:
    tail = max(10, min(2000, int(tail)))
    if is_unraid(_get(mid)):
        return unraid.logs(_get(mid), _container_name(name), tail)[-200_000:]
    return _docker(_get(mid), f"docker logs --tail {tail} {shlex.quote(_container_name(name))} 2>&1")[-200_000:]


def container_action(mid: str, name: str, action: str) -> None:
    if action not in ACTIONS:
        raise ValueError("Ukendt handling")
    if is_unraid(_get(mid)):
        return unraid.action(_get(mid), _container_name(name), action)
    machine, own = _get(mid), _own_container_id()
    found = _container_name(name) == SELF_CONTAINER
    if own and not found:
        found = _docker(machine, f"docker inspect --type container --format '{{{{.Id}}}}' {shlex.quote(name)}").startswith(own)
    if found:
        raise ValueError("Hubben kan ikke stoppe sig selv herfra. Brug Opdateringer.")
    command = f"docker {action} {shlex.quote(name)}"
    if name.startswith("aihub-vm-"):  # en testmaskine må ikke startes, mens dens disk kopieres
        from app import vms

        with vms.changing(mid, name, action):
            if action != "stop":
                vms.check_moved(name)
            _docker(machine, command, timeout=150)
        return
    _docker(machine, command, timeout=90)


def terminal_command(mid: str, container: str | None = None) -> tuple[str, str]:
    machine = _get(mid)
    if is_unraid(machine):
        raise ValueError("Unraid med nøgle har ingen terminal. Tilføj også serveren med SSH, hvis du vil have en.")
    if is_fleetdeck(machine):
        raise ValueError("FleetDeck med nøgle har ingen terminal. Brug en agent eller tilføj maskinen med SSH.")
    if not container:
        return machine["name"], shlex.join(argv(machine, tty=True))
    name = shlex.quote(_container_name(container))
    remote = f"docker exec -it {name} sh -c 'command -v bash >/dev/null && exec bash || exec sh'"
    return f"{container} · {machine['name']}", shlex.join(argv(machine, remote, docker=True, tty=True))


# --- Til agenterne ---

def sync_skill(skill_id: str, name: str, description: str, prompt: str) -> None:
    """Holder en af hubbens egne skills opdateret. Tom `prompt` fjerner den."""
    from app import skills_manager

    with _sync_lock:
        try:
            current = next((s for s in skills_manager.list_skills() if s["id"] == skill_id), None)
        except filer.FilFejl:
            return  # listen kan ikke læses. Siden fortæller det, og næste gang hubben starter, prøves der igen
        if not prompt:
            if current:
                skills_manager.delete_skill(skill_id)
            return
        if current and current.get("prompt") == prompt and current.get("description") == description:
            return
        skills_manager.upsert_skill(name=name, prompt=prompt, description=description, slug=skill_id,
                                    skill_id=skill_id if current else None, enabled=current.get("enabled", True) if current else True)


def sync_agent_skill() -> None:
    """Fortæller alle agenter hvilke maskiner de kan nå, som en fælles skill."""
    lines = []
    for m in _load():
        system = {"macos": " macOS.", "windows": " Windows. `maskine` kører kommandoen i PowerShell.", "other": ""}.get(m.get("os") or "", " Linux.")
        ways = f"`maskine {m['id']} \"<kommando>\"`"
        if is_unraid(m):
            ways = f"`maskine {m['id']} {unraid.HELP}`"
            system = f" Unraid på {m['url']}, styret med en nøgle. Ingen kommandolinje, og nøglen ligger i hubben."
        elif is_fleetdeck(m):
            ways = f"`maskine {m['id']} {fleetdeck.HELP}`"
            names = ", ".join(m.get("fleet_names") or [])
            known_txt = f" Maskiner: {names}." if names else ""
            system = (
                f" FleetDeck på {m['url']}, styret med en API-nøgle i hubben.{known_txt}"
                " Kører kommandoer og scripts på alle tilsluttede Windows-, Mac- og Linux-maskiner (macOS bruger automatisk `--user`)."
            )
        elif is_local(m):
            system = " Serveren, hubben selv kører på."
        elif not m.get("password"):
            port = f"-p {int(m['port'])} " if m.get("port") else ""
            ways += f" eller `ssh {port}{shlex.quote(m['ssh'])}`"
        root = " Kommandoer gennem `maskine` kører som root." if m.get("sudo") else ""
        docker = " Docker: ja." if m.get("docker") else ""
        data = f" Containernes data: `{m['appdata']}`." if m.get("appdata") else ""
        note = f" {m['note']}" if m.get("note") else ""
        lines.append(f"- **{m['name']}**: {ways}.{system}{docker}{root}{data}{note}")
    prompt = (
        "Du kan arbejde på disse maskiner fra hubben:\n\n" + "\n".join(lines) + "\n\n"
        "Kommandoen `maskine` virker ens for dem alle:\n"
        "- `maskine` viser listen, og om de er tændt.\n"
        "- `maskine <id> \"<kommando>\"` kører en kommando. Uddata, fejl og slutkode kommer uændret tilbage.\n"
        "- `maskine kopier <fra> <til>` kopierer filer og mapper. Den ene side skrives `<id>:/sti`.\n\n"
        "Regler:\n"
        "- Se på status og logs først (`docker ps`, `docker logs --tail 200 <navn>`, `docker inspect <navn>`).\n"
        "- Spørg brugeren, før du sletter noget, stopper en tjeneste eller genstarter en hel maskine.\n"
        "- Lav aldrig en container på en server for at prøve noget. Brug `proeverum` eller `testmaskine`.\n"
        "- Tag en kopi af en konfigurationsfil, før du ændrer den.\n"
        f"- Genstart aldrig containeren `{SELF_CONTAINER}` uden aftale. Den kører alle agenterne, også dig.\n"
        "- Skriv aldrig adgangskoder eller nøgler fra maskinerne i svar eller filer."
    ) if lines else ""
    sync_skill(SKILL_ID, "Servere og Docker",
               "Brug når opgaven handler om en server, en maskine eller en Docker-container. Viser hvilke der findes, og hvordan du når dem.", prompt)


def sync_skills() -> None:
    from app import vms

    sync_agent_skill()
    vms.sync_agent_skill()


# --- Kommandoen `maskine` ---

def _find(name: str) -> dict[str, Any] | None:
    machines = _load()
    return next((m for m in machines if m["id"] == name), None) or next((m for m in machines if m["name"].lower() == name.lower()), None)


def _pack(path: str) -> str:
    folder, name = posixpath.split(posixpath.normpath(path))
    return f"tar -C {shlex.quote(folder or '.')} -cf - {shlex.quote('./' + name)}"


def _unpack(target: str, name: str) -> str:
    """Som cp: en mappe får filen lagt ind i sig, ellers er målet det nye navn."""
    t, n = shlex.quote(target), shlex.quote(name)
    into = "mkdir -p {0} && ".format(t) if target.endswith("/") else ""
    return (f"set -e; {into}if [ -d {t} ]; then tar -C {t} -xof -; else d=$(mktemp -d \"$(dirname {t})/.aihubXXXXXX\"); "
            f"trap 'rm -rf \"$d\"' EXIT; tar -C \"$d\" -xof -; mv -f \"$d\"/{n} {t}; fi")


def copy(source: str, target: str) -> int:
    sides = []
    for text in (source, target):
        head, sep, path = text.partition(":")
        machine = _find(head) if sep and "/" not in head else None
        sides.append((machine, path if machine else text))
    (src, src_path), (dst, dst_path) = sides
    machine = src or dst
    if not machine or (src and dst):
        raise ValueError("Skriv `maskine kopier <fra> <til>`, hvor den ene side er `<id>:/sti`")
    if is_unraid(machine) or is_fleetdeck(machine):
        raise ValueError(f"{machine['name']} styres med en nøgle, så der kan ikke kopieres filer")
    if not is_local(machine) and not machine.get("sudo"):
        user, host = _split(machine["ssh"])
        remote = f"{user}@{f'[{host}]' if ':' in host else host}:"
        # "./" foran: et filnavn med kolon eller bindestreg må ikke læses som en adresse eller et valg.
        near = lambda p: p if p.startswith(("/", "./", "../")) else f"./{p}"
        pair = [remote + src_path, near(dst_path)] if src else [near(src_path), remote + dst_path]
        return subprocess.run([*_ssh_args(machine, "scp"), "-r", "-p", "-q", *pair]).returncode
    if not (src_path if src else dst_path).startswith("/"):
        raise ValueError("Skriv hele stien på maskinen, f.eks. /etc/hosts")
    name = posixpath.basename(posixpath.normpath(src_path if src else os.path.abspath(src_path)))
    if not name:
        raise ValueError("Vælg en fil eller mappe")
    near = lambda command: ["sh", "-c", command]
    pack, unpack = _pack(src_path if src else os.path.abspath(src_path)), _unpack(dst_path, name)
    first = subprocess.Popen(argv(src, pack) if src else near(pack), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    second = subprocess.run(argv(dst, unpack) if dst else near(unpack), stdin=first.stdout)
    first.stdout.close()
    return first.wait() or second.returncode


def main(args: list[str]) -> int:
    if args and args[0] in ("-h", "--help"):
        print("maskine                          viser maskinerne\nmaskine <id> \"<kommando>\"        kører en kommando\n"
              "maskine <id>                     åbner en terminal\nmaskine kopier <fra> <til>       den ene side er <id>:/sti")
        return 0
    if not args:
        for m in list_machines():
            if not m["online"]:
                state = f"svarer ikke: {m['error']}"
            elif m.get("kind") == "fleetdeck" and m.get("fleet_total") is not None:
                state = f"tændt ({m.get('fleet_online', 0)}/{m['fleet_total']} maskiner)"
            else:
                state = "tændt"
            print("\t".join([m["id"], m["name"], m["os"], "docker" if m["docker"] else "-", state, m["note"]]).rstrip())
        return 0
    if args[0] == "kopier":
        if len(args) != 3:
            raise ValueError("Skriv `maskine kopier <fra> <til>`, hvor den ene side er `<id>:/sti`")
        return copy(args[1], args[2])
    machine = _find(args[0])
    if not machine:
        raise ValueError(f"Ukendt maskine: {args[0]}. Skriv `maskine` for at se listen.")
    if is_unraid(machine):
        return unraid.command(machine, args[1:])
    if is_fleetdeck(machine):
        return fleetdeck.command(machine, args[1:])
    command = " ".join(args[1:])
    if not command and not sys.stdin.isatty():
        raise ValueError(f"Skriv en kommando: maskine {machine['id']} \"<kommando>\"")
    cmd = argv(machine, command, tty=not command)
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"Fejl: {exc}", file=sys.stderr)
        sys.exit(1)
