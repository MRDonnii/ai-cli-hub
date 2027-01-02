from __future__ import annotations

import asyncio
import ctypes
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app import handover, slots, vm_inside

APP_VERSION = "4.47.0"

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
STATUS_FILE = DATA_DIR / "self_update.json"
# Sættes før første underskrevne udgivelse. Uden nøgle kan der kun skiftes lokalt.
RELEASE_PUBLIC_KEY = "b88229cbc92ad6328d72ab502137ba9eaa55405f4975c3a5c020f855aa70bb6d"
GITHUB_API = "https://api.github.com"
GITHUB_SITE = "https://github.com"

GITHUB_REPO = os.environ.get("AI_HUB_UPDATE_REPO", "MRDonnii/ai-cli-hub")
DOCKER_HOST_SSH = os.environ.get("AI_HUB_DOCKER_SSH", "")
HOST_SRC_DIR = os.environ.get("AI_HUB_HOST_SRC_DIR", "")
CONTAINER_SRC_DIR = Path(os.environ.get("AI_HUB_CONTAINER_SRC_DIR", "/opt/ai-cli-hub-src"))
CONTAINER_NAME = os.environ.get("AI_HUB_CONTAINER_NAME", "AI-CLI-Hub")
NEW_IMAGE = os.environ.get("AI_HUB_IMAGE_NAME", "ai-cli-hub:latest")
_STARTED_AT = time.time()

_RELEASE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_RELEASE_TTL = 300
_UPDATE_TASK: asyncio.Task[Any] | None = None
_FORCE_RESTART_NOW = False
_CANCEL_WAITING = False
_CAN_CANCEL = False


def _get_active_agents() -> list[dict[str, Any]]:
    try:
        from app import claude_live, handover
        from app.chat_manager import get_active_runs_summary, load_chat
        found = get_active_runs_summary()
        # Agenter i baggrunden arbejder videre efter svaret, og en genstart ville også stoppe dem.
        rest = {*claude_live.at_work(), *handover.behind()} - {r["chat_id"] for r in found}
        return found + [{"chat_id": c, "title": (load_chat(c) or {}).get("title") or "Opgave", "status": "Arbejder i baggrunden"} for c in sorted(rest)]
    except Exception:
        return [{"title": "Kan ikke se, om agenterne er færdige"}]


def _at_work() -> list[dict[str, Any]]:
    """Det, en genstart ville afbryde: svar og planlagte opgaver, der er ved at blive gjort klar."""
    from app import scheduler_manager, vms
    return _get_active_agents() or ([{"title": "Planlagt opgave"}] if scheduler_manager.busy() else []) or [{"title": f"Installerer {x}"} for x in vms.installing()]


def _parse_version(raw: str) -> tuple[int, int, int, int, int]:
    """Parser semver som 'v4.2.0-beta.1' til sammenlignbar tuple (major, minor, patch, is_stable, pre_num)."""
    s = (raw or "").strip().lstrip("vV")
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:-(?:beta|rc|alpha)\.?(\d+))?", s, re.I)
    if not m:
        return (0, 0, 0, 0, 0)
    maj, min_, pat = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if m.group(4) is not None:
        return (maj, min_, pat, 0, int(m.group(4)))
    if "-" in s:
        return (maj, min_, pat, 0, 0)
    return (maj, min_, pat, 1, 0)


def _read_status() -> dict[str, Any]:
    if STATUS_FILE.exists():
        try:
            return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"status": "idle", "phase": "", "log": "", "updated_at": 0}


def _write_status(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = int(time.time())
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATUS_FILE)


def _rollout_command(src: str) -> str:
    """Skifter til den nye udgave på værten, frikoblet fra hubben. rollout.sh skriver, hvordan det gik. Kan den slet ikke køre, skrives det her."""
    result = shlex.quote(str(Path(src).parent / "data" / "rollout.txt"))
    script = f"""sleep 2; out=$(bash {shlex.quote(src + '/rollout.sh')} 2>&1) || echo "$(date '+%F %T') fejl: ${{out##*fejl: }}" > {result}"""
    return f"nohup bash -c {shlex.quote(script)} >/dev/null 2>&1 </dev/null &"


def _rollout_error(since: float) -> str:
    result = DATA_DIR / "rollout.txt"
    try:
        text = result.read_text(encoding="utf-8", errors="replace") if result.stat().st_mtime >= since else ""
    except OSError:
        return ""
    return text.partition(" fejl: ")[2].strip()[-300:]


def _current_job() -> dict[str, Any]:
    """Status på opdateringen. En genstart er først færdig, når det er en ny proces, der svarer."""
    job = _read_status()
    # Et "færdigt" fra før denne udgave startede, om en anden udgave, er gammelt nyt (fx når hubben siden er udrullet uden om knappen).
    # Ældre udgaver gemte kun nummeret i teksten.
    told = job.get("new_version") == APP_VERSION or f"v{APP_VERSION}" in str(job.get("phase"))
    if job.get("status") == "done" and not told and float(job.get("updated_at") or 0) < _STARTED_AT:
        return {"status": "idle", "phase": "", "log": "", "updated_at": 0}
    if job.get("status") != "restarting":
        return job
    since = float(job.get("updated_at") or 0)
    if since < _STARTED_AT:
        if job.get("new_version") in (None, APP_VERSION):
            job.update(status="done", phase=f"Opdateret og kører nu v{APP_VERSION}")
        else:
            job.update(status="error", phase=f"v{job['new_version']} startede ikke, så hubben gik tilbage til v{APP_VERSION}")
    elif problem := _rollout_error(since):
        job.update(status="error", phase=f"Genstarten mislykkedes: {problem}. Hubben kører stadig v{APP_VERSION}")
    elif time.time() - since > 300:
        job.update(status="error", phase=f"Genstarten kom ikke i gang. Hubben kører stadig v{APP_VERSION}")
    else:
        return job
    _write_status(job)
    return job


def _own_source() -> bool:
    """Ligger kildekoden på værten, hvor hubben kan nå den? Ellers hentes nye versioner kun fra GitHub."""
    return bool(DOCKER_HOST_SSH and HOST_SRC_DIR) and CONTAINER_SRC_DIR.is_dir()


def _detect_local_src_version() -> str | None:
    if not _own_source():
        return None
    cand = CONTAINER_SRC_DIR / "app" / "self_update.py"
    if cand.is_file():
        m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', cand.read_text(encoding="utf-8", errors="replace"), re.M)
        if m:
            return m.group(1)
    main_py = CONTAINER_SRC_DIR / "app" / "main.py"
    if main_py.is_file():
        m = re.search(r'version="([^"]+)"', main_py.read_text(encoding="utf-8", errors="replace"))
        if m:
            return m.group(1)
    return None


def _detect_update_mode() -> str:
    """slots: skift uden nedetid. host_ssh_build: byg billedet på værten og genstart. Ellers skal det gøres i hånden."""
    if slots.supervised():
        return "slots"
    return _rebuild_mode()


DOCKER_SOCK = Path("/var/run/docker.sock")
_MANUAL_REBUILD_MSG = (
    "Den nye version kræver en ny Docker-pakke, og hubben har ikke adgang til Docker på serveren. "
    "Opdatér containeren på serveren (på Unraid: Docker → Check for Updates → Apply Update, "
    "eller med Docker Compose: docker compose pull && docker compose up -d)."
)
_NEEDS_REBUILD_MSG = (
    "Den nye version kræver, at selve Docker-pakken opdateres. "
    "Det giver en kort genstart, og alle samtaler bliver gemt."
)


def _docker_prefix() -> list[str] | None:
    """Finder om hubben må køre Docker-kommandoer mod /var/run/docker.sock (direkte eller via sudo)."""
    if not DOCKER_SOCK.is_socket():
        return None
    for prefix in (["docker"], ["sudo", "-n", "docker"]):
        try:
            proc = subprocess.run(
                [*prefix, "version", "--format", "ok"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode == 0 and "ok" in proc.stdout:
                return prefix
        except Exception:
            continue
    return None


def _rebuild_mode() -> str:
    if _own_source():
        try:
            p = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=2", DOCKER_HOST_SSH, "echo ok"],
                capture_output=True,
                text=True,
                timeout=4,
            )
            if p.returncode == 0 and "ok" in p.stdout:
                return "host_ssh_build"
        except Exception:
            pass
    if _docker_prefix() is not None:
        return "docker_sock"
    return "manual"


def _build_container_create_body(old: dict[str, Any], old_img_cfg: dict[str, Any], new_image: str) -> tuple[dict[str, Any], list[str]]:
    """Bygger create-body til den nye container ud fra den gamle (samme mounts, env, porte, devices og netværk)."""
    cfg = old.get("Config") or {}
    host = dict(old.get("HostConfig") or {})
    keep = {k: cfg[k] for k in ("Hostname", "Domainname", "Tty", "OpenStdin", "ExposedPorts") if cfg.get(k)}
    if keep.get("Hostname") == str(old.get("Id") or "")[:12]:
        keep.pop("Hostname", None)
    was_env = set(old_img_cfg.get("Env") or [])
    own_env = [e for e in (cfg.get("Env") or []) if e not in was_env]
    was_labels = old_img_cfg.get("Labels") or {}
    labels = {k: v for k, v in (cfg.get("Labels") or {}).items() if was_labels.get(k) != v}
    body: dict[str, Any] = {
        **keep,
        "Image": new_image,
        "Env": own_env,
        "Labels": labels,
        "StopTimeout": max(100, int(cfg.get("StopTimeout") or 0)),
        "HostConfig": host,
    }
    if cfg.get("User") and cfg.get("User") != old_img_cfg.get("User"):
        body["User"] = cfg["User"]
    mode = str(host.get("NetworkMode") or "default")
    nets = (old.get("NetworkSettings") or {}).get("Networks") or {}
    extra_nets: list[str] = []
    if nets and mode not in ("default", "bridge", "host", "none") and not mode.startswith("container:"):
        net_items = list(nets.items())
        first_name, first_cfg = net_items[0]
        short_id = str(old.get("Id") or "")[:12]
        body["NetworkingConfig"] = {
            "EndpointsConfig": {
                first_name: {
                    "IPAMConfig": first_cfg.get("IPAMConfig"),
                    "Aliases": [a for a in (first_cfg.get("Aliases") or []) if a != short_id],
                }
            }
        }
        extra_nets = [n for n, _ in net_items[1:]]
    return body, extra_nets


_DOCKER_SWAP_SCRIPT = r"""
import http.client, json, socket, sys, time

old_id, old_name, new_image = sys.argv[1:4]
backup_name = f"{old_name}-forrige"

def api(method, path, body=None, allow_error=False):
    c = http.client.HTTPConnection("localhost", timeout=120)
    c.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.sock.settimeout(120)
    c.sock.connect("/var/run/docker.sock")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    data = json.dumps(body) if body is not None else None
    c.request(method, path, data, headers)
    r = c.getresponse()
    raw = r.read()
    c.close()
    if r.status >= 300:
        if allow_error:
            return r.status, raw.decode("utf-8", "replace")
        raise RuntimeError(f"Docker {method} {path} svarede {r.status}: {raw.decode('utf-8', 'replace')[:300]}")
    return (r.status, json.loads(raw or b"{}")) if allow_error else json.loads(raw or b"{}")

def exec_cmd(target, cmd):
    st, made = api("POST", f"/containers/{target}/exec", {"Cmd": cmd, "AttachStdout": True, "AttachStderr": True}, allow_error=True)
    if st >= 300 or not isinstance(made, dict) or not made.get("Id"):
        return False
    eid = made["Id"]
    c = http.client.HTTPConnection("localhost", timeout=15)
    c.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.sock.settimeout(15)
    c.sock.connect("/var/run/docker.sock")
    c.request("POST", f"/exec/{eid}/start", json.dumps({"Detach": False, "Tty": False}), {"Content-Type": "application/json"})
    r = c.getresponse()
    r.read()
    c.close()
    info = api("GET", f"/exec/{eid}/json")
    return info.get("ExitCode") == 0

def make_body(old, old_img_cfg, image):
    cfg = old.get("Config") or {}
    host = dict(old.get("HostConfig") or {})
    keep = {k: cfg[k] for k in ("Hostname", "Domainname", "Tty", "OpenStdin", "ExposedPorts") if cfg.get(k)}
    if keep.get("Hostname") == str(old.get("Id") or "")[:12]:
        keep.pop("Hostname", None)
    was_env = set(old_img_cfg.get("Env") or [])
    own_env = [e for e in (cfg.get("Env") or []) if e not in was_env]
    was_labels = old_img_cfg.get("Labels") or {}
    labels = {k: v for k, v in (cfg.get("Labels") or {}).items() if was_labels.get(k) != v}
    body = {
        **keep,
        "Image": image,
        "Env": own_env,
        "Labels": labels,
        "StopTimeout": max(100, int(cfg.get("StopTimeout") or 0)),
        "HostConfig": host,
    }
    if cfg.get("User") and cfg.get("User") != old_img_cfg.get("User"):
        body["User"] = cfg["User"]
    mode = str(host.get("NetworkMode") or "default")
    nets = (old.get("NetworkSettings") or {}).get("Networks") or {}
    extra = []
    if nets and mode not in ("default", "bridge", "host", "none") and not mode.startswith("container:"):
        items = list(nets.items())
        first_name, first_cfg = items[0]
        short_id = str(old.get("Id") or "")[:12]
        body["NetworkingConfig"] = {
            "EndpointsConfig": {
                first_name: {
                    "IPAMConfig": first_cfg.get("IPAMConfig"),
                    "Aliases": [a for a in (first_cfg.get("Aliases") or []) if a != short_id],
                }
            }
        }
        extra = [n for n, _ in items[1:]]
    return body, extra

old = api("GET", f"/containers/{old_id}/json")
old_img_cfg = (api("GET", f"/images/{old['Image']}/json").get("Config") or {})
orig_restart = (old.get("HostConfig") or {}).get("RestartPolicy") or {"Name": "no"}
body, extra_nets = make_body(old, old_img_cfg, new_image)

api("POST", f"/containers/{old_id}/stop?t=30", allow_error=True)
api("POST", f"/containers/{old_id}/update", {"RestartPolicy": {"Name": "no"}}, allow_error=True)
api("DELETE", f"/containers/{backup_name}?force=true", allow_error=True)
api("POST", f"/containers/{old_id}/rename?name={backup_name}")

created = False
try:
    api("POST", f"/containers/create?name={old_name}", body)
    created = True
    for net in extra_nets:
        api("POST", f"/networks/{net}/connect", {"Container": old_name}, allow_error=True)
    api("POST", f"/containers/{old_name}/start")
    ok = 0
    for _ in range(45):
        if exec_cmd(old_name, ["curl", "-fsS", "-m", "4", "http://127.0.0.1:8560/api/health"]):
            ok += 1
            if ok >= 2:
                break
        else:
            ok = 0
        time.sleep(2)
    if ok < 2:
        raise RuntimeError("Den nye container svarede ikke sundt")
    api("DELETE", f"/containers/{backup_name}?force=true", allow_error=True)
except Exception as exc:
    if created:
        api("POST", f"/containers/{old_name}/stop?t=15", allow_error=True)
        api("DELETE", f"/containers/{old_name}?force=true", allow_error=True)
    api("POST", f"/containers/{backup_name}/rename?name={old_name}", allow_error=True)
    api("POST", f"/containers/{old_name}/update", {"RestartPolicy": orig_restart}, allow_error=True)
    api("POST", f"/containers/{old_name}/start", allow_error=True)
    msg = f"{time.strftime('%Y-%m-%d %H:%M:%S')} fejl: {str(exc)[:260]}"
    exec_cmd(old_name, ["sh", "-c", 'printf "%s\\n" "$1" > /data/rollout.txt', "_", msg])
"""


def _fetch_latest_github_release(channel: str = "beta", force_refresh: bool = False) -> dict[str, Any]:
    now = time.time()
    cached = _RELEASE_CACHE.get(channel)
    if not force_refresh and cached and (now - cached[0] < _RELEASE_TTL):
        return cached[1]

    url = f"{GITHUB_API}/repos/{GITHUB_REPO}/releases?per_page=15"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"AI-CLI-Hub/{APP_VERSION}",
        },
    )
    info: dict[str, Any] = {
        "latest_version": APP_VERSION,
        "latest_tag": f"v{APP_VERSION}",
        "prerelease": False,
        "release_url": f"https://github.com/{GITHUB_REPO}/releases",
        "release_notes": "",
        "published_at": "",
        "fetch_error": "",
    }
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            releases = json.loads(resp.read().decode("utf-8", errors="replace"))
        if isinstance(releases, list):
            for rel in releases:
                if rel.get("draft"):
                    continue
                if channel == "stable" and rel.get("prerelease"):
                    continue
                tag = str(rel.get("tag_name") or "").strip()
                if not re.fullmatch(r"v\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.?\d+)?", tag):
                    continue
                info = {
                    "latest_version": tag.lstrip("vV"),
                    "latest_tag": tag,
                    "prerelease": bool(rel.get("prerelease")),
                    "release_url": str(rel.get("html_url") or info["release_url"]),
                    "release_notes": str(rel.get("body") or "")[:3000],
                    "published_at": str(rel.get("published_at") or ""),
                    "fetch_error": "",
                }
                break
    except Exception as exc:
        info["fetch_error"] = str(exc)

    _RELEASE_CACHE[channel] = (now, info)
    return info


def _previous() -> tuple[Path | None, str]:
    slot = slots.previous()
    if slot:
        version = slots.version_of(slot)
        if _parse_version(version) <= _parse_version(APP_VERSION):
            return slot, version
    return None, ""


def check_hub_update(force_refresh: bool = False, channel: str = "beta") -> dict[str, Any]:
    ch = "stable" if channel == "stable" else "beta"
    rel = _fetch_latest_github_release(channel=ch, force_refresh=force_refresh)
    mode = _detect_update_mode()
    local_ver = _detect_local_src_version()

    cur_t = _parse_version(APP_VERSION)
    lat_t = _parse_version(rel["latest_version"])
    loc_t = _parse_version(local_ver or APP_VERSION)

    github_newer = lat_t > cur_t
    local_newer = loc_t > cur_t
    job = _current_job()

    rmode = _rebuild_mode()
    return {
        "current_version": APP_VERSION,
        "previous_version": _previous()[1] if mode == "slots" else "",
        "local_src_version": local_ver,
        "latest_version": rel["latest_version"],
        "latest_tag": rel["latest_tag"],
        "prerelease": rel["prerelease"],
        "update_available": github_newer or local_newer,
        "github_update_available": github_newer,
        "local_rebuild_available": local_newer,
        "release_url": rel["release_url"],
        "release_notes": rel["release_notes"],
        "published_at": rel["published_at"],
        "fetch_error": rel["fetch_error"],
        "repo": GITHUB_REPO,
        "channel": ch,
        "mode": mode,
        "can_self_update": mode in ("slots", "host_ssh_build", "docker_sock"),
        "can_rebuild": rmode in ("host_ssh_build", "docker_sock"),
        "rebuild_mode": rmode,
        "no_downtime": mode == "slots",
        "active_agents": _get_active_agents(),
        "job": job,
    }


def get_update_job_status() -> dict[str, Any]:
    job = _current_job()
    return {"current_version": APP_VERSION, "active_agents": _get_active_agents(), "job": job}


def _asset(url: str, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"AI-CLI-Hub/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError("Filen fra GitHub er for stor")
    return data


def _download_release(tag: str, target: Path) -> Path:
    """Underskriften gælder også mærket. GitHubs skiftende, automatiske arkiv bruges aldrig."""
    if not RELEASE_PUBLIC_KEY:
        raise RuntimeError("Hubben mangler den offentlige nøgle til at tjekke udgivelser")
    name = f"ai-cli-hub-{tag}.tar.gz"
    url = f"{GITHUB_SITE}/{GITHUB_REPO}/releases/download/{tag}/{name}"
    try:
        checksum = _asset(url + ".sha256", 512)
        signature = _asset(url + ".sha256.sig", 64)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(RELEASE_PUBLIC_KEY)).verify(signature, checksum)
    except (OSError, InvalidSignature, ValueError) as exc:
        raise RuntimeError("Udgivelsens underskrift mangler eller kunne ikke bekræftes") from exc
    package = _asset(url, 128 * 1024 * 1024)
    if checksum != f"{hashlib.sha256(package).hexdigest()}  {name}\n".encode():
        raise RuntimeError("Kildepakken passer ikke til den underskrevne kontrolsum")

    tgz_path = target / name
    tgz_path.write_bytes(package)
    extract_dir = target / "extracted"
    with tarfile.open(tgz_path, "r:gz") as tf:
        if any(not (m.isfile() or m.isdir()) for m in tf):
            raise RuntimeError("Kildepakken indeholder genveje eller særlige filer")
        tf.extractall(extract_dir, filter="data")
    roots = list(extract_dir.iterdir())
    required = ("app/main.py", "app/serve.py", "app/self_update.py", "supervisor.py", "BASE", "Dockerfile", "requirements.txt", "vmnet.c")
    if len(roots) != 1 or not all((roots[0] / p).is_file() for p in required):
        raise RuntimeError("Kildepakken mangler filer")
    if not any(p.is_file() for p in (roots[0] / "bin").glob("*")) or slots.base_of(roots[0]) <= 0:
        raise RuntimeError("Kildepakken mangler filer eller et gyldigt BASE-nummer")
    version = slots.version_of(roots[0])
    # Udgivelsen kan hedde vX.Y.Z-beta.1, selv om selve hubben hedder X.Y.Z.
    if version not in (tag[1:], tag[1:].partition("-")[0]) or _parse_version(version) < _parse_version(APP_VERSION):
        raise RuntimeError("Pakkens version er ældre eller passer ikke til udgivelsen")
    return roots[0]


def _local_profile(root: Path) -> None:
    """Brug installationens egne navne, også efter næste opdatering fra den offentlige udgave."""
    from app import accounts

    old = CONTAINER_SRC_DIR
    fixed = {a["id"]: a["home"] for a in accounts._FIXED}
    primary, secondary = [name for name in fixed if name.startswith("claude-")]
    main = (old / "app/main.py").read_text(encoding="utf-8")
    if primary == "claude-primary" or (primary not in main and not (old / "rollout.sh").is_file()):
        return
    home = accounts.HOME
    names = {"claude-primary": primary, "claude-secondary": secondary, ".codex-secondary": fixed["codex-2"], "/home/aihub": str(home)}
    for path in (root / "app").rglob("*"):
        if not path.is_file() or path.suffix not in (".py", ".js", ".css", ".html"):
            continue
        text = path.read_text(encoding="utf-8")
        if path == root / "app/self_update.py":
            # Den offentlige udgave har ingen vært til genstart. Bevar også selve oversættelsestabellen.
            own = (old / "app/self_update.py").read_text(encoding="utf-8")
            for line in re.findall(r"^(?:DOCKER_HOST_SSH|HOST_SRC_DIR|CONTAINER_SRC_DIR|NEW_IMAGE) = .+$", own, re.M):
                text = re.sub("^" + line.split()[0] + " = .+$", lambda _: line, text, flags=re.M)
        else:
            for public, local in names.items():
                text = text.replace(public, local)
            if path.name in ("rc_manager.py", "app_projects.py"):
                p_short = primary.split("-", 1)[1]
                s_short = secondary.split("-", 1)[1]
                for old_s, new_s in (
                    ('"primary"', f'"{p_short}"'),
                    ("'primary'", f"'{p_short}'"),
                    ('"secondary"', f'"{s_short}"'),
                    ("'secondary'", f"'{s_short}'"),
                    ("-primary", f"-{p_short}"),
                    ("-secondary", f"-{s_short}"),
                    ("=primary", f"={p_short}"),
                    ("=secondary", f"={s_short}"),
                ):
                    text = text.replace(old_s, new_s)
        path.write_text(text, encoding="utf-8")

    # Det offentlige billede starter vagten direkte. Her klargør vores eget startscript først maskinerne.
    docker = root / "Dockerfile"
    text = re.sub(r"(?<![\w.-])aihub(?![\w.-])", home.name, docker.read_text(encoding="utf-8"))
    if (old / "entrypoint.sh").is_file() and "entrypoint.sh" not in text:
        text += '\nUSER root\nCOPY --chmod=0755 entrypoint.sh /opt/ai-cli-hub/\nENTRYPOINT ["/usr/bin/tini", "-s", "--", "/opt/ai-cli-hub/entrypoint.sh"]\n'
    docker.write_text(text, encoding="utf-8")


def _keep_additions(src: Path, stage: Path) -> None:
    """Skeln mellem egne tilføjelser og filer, som er udgået siden sidste udgivelse."""
    manifest = ".hub-release.json"

    def contents(folder: Path) -> dict[str, list[str]]:
        return {
            "files": [str(p.relative_to(folder)) for part in ("app", "bin") for p in (folder / part).rglob("*")
                      if p.is_file() and "__pycache__" not in p.parts],
            "packages": sorted(slots._lines(folder / "requirements.txt")),
        }

    # Første gang sammenlignes med den installerede kode. I billedet ligger bin i /usr/local.
    if (src / manifest).is_file():
        old = json.loads((src / manifest).read_text())
    else:
        installed = slots.IMAGE if slots.version_of(src) == slots.version_of(slots.IMAGE) else Path(__file__).resolve().parents[1]
        old = contents(installed)
        if installed == slots.IMAGE and not (installed / "bin").is_dir():
            old["files"].extend(f"bin/{p.name}" for p in (src / "bin").glob("*") if (Path("/usr/local/bin") / p.name).is_file())
    new = contents(stage)
    (stage / manifest).write_text(json.dumps(new))
    own = contents(src)
    for path in set(own["files"]) - set(old["files"]) - set(new["files"]):
        if (src / path).is_symlink():
            continue
        (stage / path).parent.mkdir(parents=True, exist_ok=True)
        os.link(src / path, stage / path)

    def package(line: str) -> str:
        return re.split(r"[\[<>=!~; ]", line, maxsplit=1)[0].lower().replace("_", "-")

    managed = {package(line) for line in old["packages"] + new["packages"]}
    extra = [line for line in own["packages"] if package(line) not in managed]
    if extra:
        with (stage / "requirements.txt").open("a") as out:
            out.write("\n" + "\n".join(extra) + "\n")


def _stage_release(root: Path) -> Path:
    """Byg en komplet nabomappe. Kun udgivelsens egne mapper erstattes, så slettede filer også forsvinder."""
    src = CONTAINER_SRC_DIR
    if src.is_symlink() or os.path.ismount(src):
        raise RuntimeError("Kildemappen kan ikke byttes sikkert. Opdatér den på serveren")
    # Ejer serveren mappen udenom, kan hubben kun skrive i selve kilden. Så ligger den nye udgave dér, og delene byttes hver for sig.
    beside = os.access(src.parent, os.W_OK)
    if not beside:
        for old in src.glob(f".{src.name}-forrige-*"):  # hubbens egen sikkerhedskopi fra sidste gang
            shutil.rmtree(old, ignore_errors=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{src.name}-forrige-", dir=src.parent if beside else src))
    try:
        # Egne filer, bl.a. rollout.sh og .env, hverken læses eller overskrives.
        managed = {"app", "bin", "BASE", "Dockerfile", "supervisor.py", "requirements.txt", "vmnet.c"}
        if (root / "entrypoint.sh").is_file() and not (src / "rollout.sh").exists():
            managed.add("entrypoint.sh")
        if (root / ".dockerignore").is_file():
            managed.add(".dockerignore")
        shutil.copytree(src, stage, symlinks=True, copy_function=os.link, dirs_exist_ok=True,
                        ignore=lambda folder, _: managed | {".hub-release.json", stage.name} if Path(folder) == src else set())
        for name in managed:
            if (root / name).is_dir():
                shutil.copytree(root / name, stage / name)
            else:
                shutil.copy2(root / name, stage / name)
        _local_profile(stage)
        _keep_additions(src, stage)
        return stage
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def _exchange(stage: Path) -> None:
    """Linux bytter begge mappenavne i ét trin. Ingen periode med en halv eller manglende kilde."""
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    src = CONTAINER_SRC_DIR

    def swap(a: Path, b: Path) -> None:
        both = os.path.lexists(b)
        if rename(-100, os.fsencode(a), -100, os.fsencode(b), 2 if both else 1):  # AT_FDCWD, RENAME_EXCHANGE eller RENAME_NOREPLACE
            raise RuntimeError(f"Kildemapperne kunne ikke byttes sikkert. {os.strerror(ctypes.get_errno())}")

    if stage.parent != src:
        swap(stage, src)
        return
    done: list[tuple[Path, Path, bool]] = []
    marker = stage / ".nye-dele"  # det, der ikke var der før, så et bytte tilbage også fjerner det igen
    added = json.loads(marker.read_text()) if marker.is_file() else []
    try:
        for name in added:
            swap(src / name, stage / name)
            done.append((src / name, stage / name, False))
        for part in sorted(stage.iterdir()):
            here = src / part.name
            if part == marker or part.name in added:
                continue
            if here.exists() and part.is_file() and os.path.samefile(part, here):
                continue  # en af serverens egne filer. Den er ikke ændret
            had = os.path.lexists(here)
            swap(part, here)
            done.append((part, here, had))
        marker.write_text(json.dumps([part.name for part, here, had in done if not had and here.parent == src]))
    except BaseException:
        for part, here, had in reversed(done):
            swap(part, here) if had else swap(here, part)
        raise


class _Cancelled(Exception):
    pass


def _check_cancelled() -> None:
    if _CANCEL_WAITING:
        raise _Cancelled


async def _switch_without_downtime(slot: Path, say: Any, save: Any) -> None:
    """Den nye udgave starter ved siden af. Svar, der er i gang, gøres færdige af den gamle."""
    global _CAN_CANCEL
    new_version = slots.version_of(slot)
    say(f"Starter {new_version} ved siden af {APP_VERSION}...")
    while True:
        _check_cancelled()
        _CAN_CANCEL = False  # vagten kan nu være i gang med at skifte
        save("running", "Prøver den nye version, før der skiftes...")
        res = await asyncio.to_thread(slots.switch, slot)
        if res.get("ok"):
            say(f"✓ Skiftet til {new_version} uden nedetid")
            save("done", f"Hubben kører nu v{new_version}", new_version=new_version)
            return
        if not res.get("busy"):
            raise RuntimeError(f"{res.get('error') or 'ukendt fejl'}. Hubben kører stadig v{APP_VERSION}")
        _CAN_CANCEL = True
        save("running", f"Venter: {res.get('error')}")
        await asyncio.sleep(3)


async def _docker_sock_self_update(
    root: Path,
    rel: dict[str, Any] | None,
    new_version: str,
    restart_policy: str,
    say: Any,
    save: Any,
) -> None:
    """Henter det nye GHCR-image og erstatter hubbens egen container via en frikoblet hjælpecontainer (med rollback)."""
    global _CAN_CANCEL
    from app import machines_manager as mm

    prefix = await asyncio.to_thread(_docker_prefix)
    if prefix is None:
        raise RuntimeError(_MANUAL_REBUILD_MSG)
    target_ref = await asyncio.to_thread(mm._own_container_id) or CONTAINER_NAME
    insp = await asyncio.to_thread(
        subprocess.run,
        [*prefix, "inspect", target_ref],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if insp.returncode != 0:
        raise RuntimeError("Kunne ikke finde hubbens egen Docker-container.")
    info_list = json.loads(insp.stdout or "[]")
    if not info_list:
        raise RuntimeError("Kunne ikke finde hubbens egen Docker-container.")
    old_id = str(info_list[0].get("Id") or "")
    old_name = str(info_list[0].get("Name") or "").lstrip("/")
    if not old_id or not old_name:
        raise RuntimeError("Kunne ikke finde hubbens egen Docker-container.")

    repo_l = f"ghcr.io/{GITHUB_REPO.lower()}"
    candidates: list[str] = []
    if rel and rel.get("latest_tag"):
        candidates.append(f"{repo_l}:{rel['latest_tag']}")
    candidates.append(f"{repo_l}:latest")

    chosen_image = ""
    needed_base = slots.base_of(root)
    for cand in candidates:
        _check_cancelled()
        say(f"Henter Docker-image {cand}...")
        save("running", "Henter ny Docker-pakke...")
        proc = await asyncio.create_subprocess_exec(
            *prefix, "pull", cand,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            txt = line.decode("utf-8", errors="replace").rstrip()
            if txt:
                say(txt)
        rc = await proc.wait()
        if rc == 0:
            chosen_image = cand
            break
    if not chosen_image:
        raise RuntimeError("Det nye Docker-image er endnu ikke færdigbygget på GitHub. Prøv igen om et par minutter.")

    base_chk = await asyncio.to_thread(
        subprocess.run,
        [*prefix, "run", "--rm", "--entrypoint", "cat", chosen_image, "/opt/ai-cli-hub/BASE"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
    )
    try:
        img_base = int((base_chk.stdout or "").strip()) if base_chk.returncode == 0 else 0
    except ValueError:
        img_base = 0
    if img_base < needed_base:
        raise RuntimeError("Det nye Docker-image er endnu ikke færdigbygget på GitHub. Prøv igen om et par minutter.")

    if restart_policy != "force":
        while not _FORCE_RESTART_NOW and (active := _at_work()):
            _check_cancelled()
            names = ", ".join(a.get("title", "Opgave")[:32] for a in active[:3])
            save("waiting_for_agents", f"Venter på {len(active)} opgaver. {names}")
            await asyncio.sleep(2)

    _CAN_CANCEL = False
    handover.rest(True)
    if await asyncio.to_thread(vm_inside.on):
        save("running", "Slukker testmaskinerne pænt...")
    await asyncio.to_thread(vm_inside.stop_all)
    save("restarting", "Opdaterer Docker-containeren (tager under et minut)...", new_version=new_version)

    run_res = await asyncio.to_thread(
        subprocess.run,
        [
            *prefix, "run", "-d", "--rm", "--user", "root",
            "--label", "dk.aihub.helper=self-update",
            "-v", "/var/run/docker.sock:/var/run/docker.sock",
            "--entrypoint", "/opt/ai-cli-hub/venv/bin/python",
            chosen_image, "-c", _DOCKER_SWAP_SCRIPT, old_id, old_name, chosen_image,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if run_res.returncode != 0:
        raise RuntimeError(f"Kunne ikke starte opdateringen: {(run_res.stderr or '').strip()[-240:]}")
    while _current_job().get("status") == "restarting":
        await asyncio.sleep(2)


async def _run_self_update_worker(
    source: str,
    channel: str,
    restart_policy: str = "wait",
    confirm_rebuild: bool = False,
) -> None:
    global _CAN_CANCEL
    log_lines: list[str] = []
    stage = None
    exchanged = False
    rollout_started = False

    def _save(status: str, phase: str, **extra: Any) -> None:
        _write_status({
            "status": status,
            "phase": phase,
            "cancellable": _CAN_CANCEL and status in ("running", "waiting_for_agents"),
            "log": "\n".join(log_lines[-80:]),
            "started_at": started_at,
            **extra,
        })

    def say(text: str) -> None:
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] {text}")

    def activate_source() -> None:
        nonlocal exchanged
        _check_cancelled()
        if stage:
            _exchange(stage)
            exchanged = True
            say(f"Den forrige kildekode er gemt i {stage.name}")

    started_at = int(time.time())
    say(f"Starter opdatering ({source}, {channel})")
    _save("running", "Forbereder opdatering...")

    try:
        if source == "previous":
            slot, _ = await asyncio.to_thread(_previous)
            if not slot:
                raise RuntimeError("Den forrige udgave er ikke længere tilgængelig")
            await _switch_without_downtime(slot, say, _save)
            return

        mode = await asyncio.to_thread(_detect_update_mode)
        if mode not in ("slots", "host_ssh_build", "docker_sock"):
            raise RuntimeError(_MANUAL_REBUILD_MSG)
        own_src = _own_source()
        local = await asyncio.to_thread(_detect_local_src_version) if own_src else None
        rel = None
        if source == "github" or not own_src or (source == "auto" and _parse_version(local or "") <= _parse_version(APP_VERSION)):
            rel = await asyncio.to_thread(_fetch_latest_github_release, channel, True)
        _check_cancelled()
        with tempfile.TemporaryDirectory(prefix="aihub-upd-") as tmpdir:
            if rel and (source == "github" or not own_src or _parse_version(rel["latest_version"]) > _parse_version(APP_VERSION)):
                if rel.get("fetch_error"):
                    raise RuntimeError(rel["fetch_error"])
                say(f"Henter {rel['latest_tag']} fra GitHub ({GITHUB_REPO})...")
                _save("running", f"Henter {rel['latest_tag']}...")
                root = await asyncio.to_thread(_download_release, rel["latest_tag"], Path(tmpdir))
                _check_cancelled()
                if own_src:
                    stage = root = await asyncio.to_thread(_stage_release, root)
            else:
                say("Bruger den lokale kildekode")
                root = CONTAINER_SRC_DIR
            _check_cancelled()
            new_version = slots.version_of(root)
            if mode == "slots":
                _save("running", "Gør den nye version klar...")
                try:
                    slot = await asyncio.to_thread(slots.prepare, root, say)
                except slots.NeedsRebuild as exc:
                    rmode = await asyncio.to_thread(_rebuild_mode)
                    if rmode not in ("host_ssh_build", "docker_sock"):
                        raise RuntimeError(_MANUAL_REBUILD_MSG)
                    if not confirm_rebuild:
                        _save(
                            "needs_rebuild",
                            _NEEDS_REBUILD_MSG,
                            new_version=new_version,
                            rebuild_source=source,
                            rebuild_mode=rmode,
                        )
                        return
                    say(str(exc))
                    if rmode == "docker_sock" or not own_src:
                        await _docker_sock_self_update(root, rel, new_version, restart_policy, say, _save)
                        return
                else:
                    activate_source()
                    await _switch_without_downtime(slot, say, _save)
                    stage = None  # behold den gamle mappe som sikkerhedskopi
                    return
            elif mode == "docker_sock":
                await _docker_sock_self_update(root, rel, new_version, restart_policy, say, _save)
                return

        _check_cancelled()
        build_dir = str((Path(HOST_SRC_DIR) if stage.parent == CONTAINER_SRC_DIR else Path(HOST_SRC_DIR).parent) / stage.name) if stage else HOST_SRC_DIR
        _save("running", "Bygger nyt Docker-image...")
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] Bygger {NEW_IMAGE} på værten...")
        build_cmd = f"docker build -t {shlex.quote(NEW_IMAGE)} {shlex.quote(build_dir)}"
        proc = await asyncio.create_subprocess_exec(
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", DOCKER_HOST_SSH, build_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            txt = line.decode("utf-8", errors="replace").rstrip()
            if txt:
                log_lines.append(txt)
                if len(log_lines) % 5 == 0:
                    _save("running", "Bygger nyt Docker-image...")
        rc = await proc.wait()
        _check_cancelled()
        if rc != 0:
            raise RuntimeError(f"Docker build fejlede (kode {rc})")

        if restart_policy != "force":
            while not _FORCE_RESTART_NOW and (active := _at_work()):
                _check_cancelled()
                names = ", ".join(a.get("title", "Opgave")[:32] for a in active[:3])
                _save("waiting_for_agents", f"Venter på {len(active)} opgaver. {names}")
                await asyncio.sleep(2)

        activate_source()  # også når den sidste agent netop er blevet færdig
        _CAN_CANCEL = False
        handover.rest(True)  # herfra begynder køen og planen ikke på noget nyt, som genstarten ville afbryde
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] ✓ Docker-image bygget! Genstarter {CONTAINER_NAME}...")
        _save("running", "Gør klar til genstart...")
        if await asyncio.to_thread(vm_inside.on):  # de kører inde i containeren, og Docker venter ikke længe
            _save("running", "Slukker testmaskinerne pænt...")
        await asyncio.to_thread(vm_inside.stop_all)
        _save("restarting", "Genstarter AI CLI Hub (tager under et minut)...", new_version=new_version)

        # 2. Skift til den nye udgave på værten. Svarer den ikke, starter rollout.sh den forrige igen.
        rproc = await asyncio.create_subprocess_exec(
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", DOCKER_HOST_SSH, _rollout_command(HOST_SRC_DIR),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await rproc.communicate()
        if rproc.returncode != 0:
            raise RuntimeError(f"Serveren kunne ikke genstarte hubben: {err.decode('utf-8', errors='replace').strip()[-300:] or f'kode {rproc.returncode}'}")
        rollout_started = True
        while _current_job().get("status") == "restarting":  # lykkes det, lukkes denne udgave her
            await asyncio.sleep(2)
        rollout_started = False  # rollout.sh meldte fejl, så den gamle kører videre, og kildekoden skal byttes tilbage
    except _Cancelled:
        _save("idle", "Opdateringen blev annulleret")
    except Exception as exc:
        log_lines.append(f"Fejl: {exc}")
        _save("error", f"Opdatering fejlede: {exc}")
    finally:
        _CAN_CANCEL = False
        handover.rest(False)
        vm_inside.open_again()
        if stage and exchanged and not rollout_started:
            try:
                _exchange(stage)
            except Exception as exc:
                _save("error", f"Den gamle kildekode ligger i {stage.name}. {exc}")
                return
        if stage and not rollout_started:
            await asyncio.to_thread(shutil.rmtree, stage, True)


async def start_hub_self_update(
    source: str = "auto",
    channel: str = "beta",
    restart_policy: str = "ask",
    confirm_rebuild: bool = False,
) -> dict[str, Any]:
    global _UPDATE_TASK, _CANCEL_WAITING, _FORCE_RESTART_NOW, _CAN_CANCEL
    cur = _read_status()
    if _UPDATE_TASK and not _UPDATE_TASK.done():
        return {"blocked": False, "active_agents": _get_active_agents(), "job": cur}
    policy = restart_policy if restart_policy in ("ask", "wait", "force") else "ask"
    active = _get_active_agents()
    if policy == "ask" and active and (confirm_rebuild or not await asyncio.to_thread(slots.supervised)):
        return {"blocked": True, "active_agents": active, "job": cur}
    src = source if source in ("auto", "github", "local", "previous") else "auto"
    ch = "stable" if channel == "stable" else "beta"
    # Under prøvetiden kan begge udgaver modtage kald. Kun én må ændre kilden og den fælles status.
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock = (DATA_DIR / "self_update.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return {"blocked": False, "active_agents": active, "job": _read_status()}
    _CANCEL_WAITING = _FORCE_RESTART_NOW = False
    _CAN_CANCEL = True
    _UPDATE_TASK = asyncio.create_task(
        _run_self_update_worker(src, ch, "force" if policy == "force" else "wait", confirm_rebuild=confirm_rebuild)
    )
    _UPDATE_TASK.add_done_callback(lambda _: lock.close())
    await asyncio.sleep(0.05)
    return {"blocked": False, "active_agents": active, "job": _read_status()}


def force_restart_waiting_update() -> dict[str, Any]:
    global _FORCE_RESTART_NOW
    _FORCE_RESTART_NOW = True
    return get_update_job_status()


def cancel_waiting_update() -> dict[str, Any]:
    global _CANCEL_WAITING
    if _read_status().get("status") == "needs_rebuild" and not (_UPDATE_TASK and not _UPDATE_TASK.done()):
        _write_status({"status": "idle", "phase": "Opdateringen blev annulleret", "log": ""})
        return {**get_update_job_status(), "cancelled": True}
    if _CAN_CANCEL:
        _CANCEL_WAITING = True
    return {**get_update_job_status(), "cancelled": _CAN_CANCEL}
