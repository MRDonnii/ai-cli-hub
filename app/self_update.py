from __future__ import annotations

import asyncio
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

from app import handover, slots, vm_inside

APP_VERSION = "4.30.0"

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
STATUS_FILE = DATA_DIR / "self_update.json"
BACKUP_DIR = DATA_DIR / "backups"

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


def _get_active_agents() -> list[dict[str, Any]]:
    try:
        from app import claude_live, handover
        from app.chat_manager import get_active_runs_summary, load_chat
        found = get_active_runs_summary()
        # Agenter i baggrunden arbejder videre efter svaret, og en genstart ville også stoppe dem.
        rest = {*claude_live.at_work(), *handover.behind()} - {r["chat_id"] for r in found}
        return found + [{"chat_id": c, "title": (load_chat(c) or {}).get("title") or "Opgave", "status": "Arbejder i baggrunden"} for c in sorted(rest)]
    except Exception:
        return []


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
    if Path("/var/run/docker.sock").exists():
        return "docker_sock"
    return "manual"


def _fetch_latest_github_release(channel: str = "beta", force_refresh: bool = False) -> dict[str, Any]:
    now = time.time()
    cached = _RELEASE_CACHE.get(channel)
    if not force_refresh and cached and (now - cached[0] < _RELEASE_TTL):
        return cached[1]

    url = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=15"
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
        "tarball_url": "",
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
                if not tag:
                    continue
                info = {
                    "latest_version": tag.lstrip("vV"),
                    "latest_tag": tag,
                    "prerelease": bool(rel.get("prerelease")),
                    "release_url": str(rel.get("html_url") or info["release_url"]),
                    "release_notes": str(rel.get("body") or "")[:3000],
                    "published_at": str(rel.get("published_at") or ""),
                    "tarball_url": str(rel.get("tarball_url") or ""),
                    "fetch_error": "",
                }
                break
    except Exception as exc:
        info["fetch_error"] = str(exc)

    _RELEASE_CACHE[channel] = (now, info)
    return info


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

    return {
        "current_version": APP_VERSION,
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
        "can_self_update": mode in ("slots", "host_ssh_build"),
        "no_downtime": mode == "slots",
        "active_agents": _get_active_agents(),
        "job": job,
    }


def get_update_job_status() -> dict[str, Any]:
    job = _current_job()
    return {"current_version": APP_VERSION, "active_agents": _get_active_agents(), "job": job}


def _download_release(tarball_url: str, target: Path) -> Path:
    """Henter og pakker en udgivelse fra GitHub ud. Svarer med mappen, kildekoden ligger i."""
    tgz_path = target / "release.tar.gz"
    req = urllib.request.Request(tarball_url, headers={"User-Agent": f"AI-CLI-Hub/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        tgz_path.write_bytes(resp.read())
    extract_dir = target / "extracted"
    with tarfile.open(tgz_path, "r:gz") as tf:
        tf.extractall(extract_dir, filter="data")
    roots = [p for p in extract_dir.iterdir() if p.is_dir()]
    if not roots or not (roots[0] / "app").is_dir():
        raise RuntimeError("Udgivelsen kunne ikke pakkes ud")
    return roots[0]


def _apply_release_to_src(rel_root: Path, log_lines: list[str]) -> None:
    """Lægger udgivelsen over i kildemappen på værten. Den gamle gemmes først."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    backup_path = BACKUP_DIR / f"src-v{APP_VERSION}-{ts}.tar.gz"
    with tarfile.open(backup_path, "w:gz") as tf:
        tf.add(CONTAINER_SRC_DIR / "app", arcname="app")
    log_lines.append(f"✓ Backup gemt: {backup_path.name}")
    for ob in sorted(BACKUP_DIR.glob("src-*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True)[5:]:
        ob.unlink(missing_ok=True)

    updated_count = 0
    for src_file in (rel_root / "app").rglob("*"):
        if not src_file.is_file() or "__pycache__" in src_file.parts:
            continue
        dst_file = CONTAINER_SRC_DIR / "app" / src_file.relative_to(rel_root / "app")
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        dst_file.write_bytes(src_file.read_bytes())
        updated_count += 1
    log_lines.append(f"✓ Opdaterede {updated_count} kildefiler fra GitHub-release")
    # Dockerfile og hjælpeprogrammer hører til udgivelsen. docker-compose.yml og .env er dine egne og røres ikke.
    for name in ("Dockerfile", "vmnet.c", "supervisor.py", "BASE", *(f"bin/{p.name}" for p in (rel_root / "bin").glob("*"))):
        if (rel_root / name).is_file():
            (CONTAINER_SRC_DIR / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(rel_root / name, CONTAINER_SRC_DIR / name)
    _add_requirements(rel_root / "requirements.txt", log_lines)


def _add_requirements(new_file: Path, log_lines: list[str]) -> None:
    """Nye Python-pakker i udgivelsen skal med, ellers kan den nye kode ikke starte. Egne linjer bliver stående."""
    own_file = CONTAINER_SRC_DIR / "requirements.txt"
    if not new_file.is_file() or not own_file.is_file():
        return
    name = lambda line: re.split(r"[\[<>=!~; ]", line.strip(), maxsplit=1)[0].lower().replace("_", "-")
    own = own_file.read_text(encoding="utf-8")
    have = {name(line) for line in own.splitlines()}
    missing = [line.strip() for line in new_file.read_text(encoding="utf-8").splitlines() if name(line) and not line.lstrip().startswith("#") and name(line) not in have]
    if missing:
        own_file.write_text(own.rstrip("\n") + "\n" + "\n".join(missing) + "\n", encoding="utf-8")
        log_lines.append(f"✓ Nye pakker: {', '.join(missing)}")


async def _switch_without_downtime(root: Path, say: Any, save: Any) -> None:
    """Den nye udgave starter ved siden af. Svar, der er i gang, gøres færdige af den gamle, og agenterne kører videre."""
    save("running", "Gør den nye version klar...")
    slot = await asyncio.to_thread(slots.prepare, root, say)
    new_version = slots.version_of(slot)
    say(f"Starter {new_version} ved siden af {APP_VERSION}...")
    while True:
        save("running", "Prøver den nye version, før der skiftes...")
        # Lykkes det, kører denne udgave kun videre for at gøre sine svar færdige. Derfor gemmes resultatet med det samme.
        res = await asyncio.to_thread(slots.switch, slot)
        if res.get("ok"):
            say(f"✓ Skiftet til {new_version} uden nedetid")
            save("done", f"Opdateret og kører nu v{new_version}", new_version=new_version)
            return
        if not res.get("busy"):
            raise RuntimeError(f"{res.get('error') or 'ukendt fejl'}. Hubben kører stadig v{APP_VERSION}")
        if _CANCEL_WAITING:
            save("idle", "Opdateringen blev annulleret")
            return
        save("running", f"Venter: {res.get('error')}")
        await asyncio.sleep(3)


async def _run_self_update_worker(source: str, channel: str, restart_policy: str = "wait") -> None:
    global _FORCE_RESTART_NOW, _CANCEL_WAITING
    _FORCE_RESTART_NOW = False
    _CANCEL_WAITING = False
    log_lines: list[str] = []

    def _save(status: str, phase: str, **extra: Any) -> None:
        _write_status({
            "status": status,
            "phase": phase,
            "log": "\n".join(log_lines[-80:]),
            "started_at": started_at,
            **extra,
        })

    started_at = int(time.time())
    log_lines.append(f"[{time.strftime('%H:%M:%S')}] Starter AI CLI Hub opdatering (kilde: {source}, kanal: {channel}, genstart: {restart_policy})...")
    _save("running", "Forbereder opdatering...")

    try:
        info = await asyncio.to_thread(check_hub_update, True, channel)
        if not info["can_self_update"]:
            raise RuntimeError(
                "Automatisk selv-opdatering kræver host-adgang. Kør i stedet: git pull && docker compose up -d --build"
            )

        say = lambda text: log_lines.append(f"[{time.strftime('%H:%M:%S')}] {text}")
        own_src = _own_source()
        rel = await asyncio.to_thread(_fetch_latest_github_release, channel, True)
        with tempfile.TemporaryDirectory(prefix="aihub-upd-") as tmpdir:
            if source == "github" or not own_src or (source == "auto" and info["github_update_available"] and not info["local_rebuild_available"]):
                if not rel.get("tarball_url"):
                    raise RuntimeError(rel.get("fetch_error") or "Ingen release-pakke fundet på GitHub")
                say(f"Henter {rel['latest_tag']} fra GitHub ({GITHUB_REPO})...")
                _save("running", f"Henter {rel['latest_tag']}...")
                root = await asyncio.to_thread(_download_release, rel["tarball_url"], Path(tmpdir))
                if own_src:
                    await asyncio.to_thread(_apply_release_to_src, root, log_lines)
                    root = CONTAINER_SRC_DIR
            else:
                say(f"Bruger den lokale kildekode ({HOST_SRC_DIR})...")
                root = CONTAINER_SRC_DIR
            if info["mode"] == "slots":
                try:
                    await _switch_without_downtime(root, say, _save)
                    return
                except slots.NeedsRebuild as exc:
                    if await asyncio.to_thread(_rebuild_mode) != "host_ssh_build":
                        raise RuntimeError(f"{exc} Kør på serveren: git pull && docker compose up -d --build")
                    say(str(exc))

        _save("running", "Bygger nyt Docker-image...")
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] Bygger {NEW_IMAGE} på værten...")
        build_cmd = f"docker build -t {shlex.quote(NEW_IMAGE)} {shlex.quote(HOST_SRC_DIR)}"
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
        if rc != 0:
            raise RuntimeError(f"Docker build fejlede (kode {rc})")

        if restart_policy != "force":
            active = _at_work()
            if active:
                log_lines.append(f"[{time.strftime('%H:%M:%S')}] ✓ Docker-image er bygget! Venter på {len(active)} aktiv(e) agent(er) før genstart...")
                while active and not _FORCE_RESTART_NOW:
                    if _CANCEL_WAITING:
                        log_lines.append(f"[{time.strftime('%H:%M:%S')}] ✕ Ventende genstart annulleret — det nye image er klar til senere genstart.")
                        _save("idle", "Genstart annulleret (image er bygget og klar)")
                        return
                    names = ", ".join(a.get("title", "Opgave")[:32] for a in active[:3])
                    _save("waiting_for_agents", f"Image er klar · venter på {len(active)} aktiv(e) agent(er): {names}")
                    await asyncio.sleep(2)
                    active = _at_work()
                if _FORCE_RESTART_NOW:
                    log_lines.append(f"[{time.strftime('%H:%M:%S')}] ⚡ Bruger valgte tvungen genstart med det samme.")
                else:
                    log_lines.append(f"[{time.strftime('%H:%M:%S')}] ✓ Alle agenter er færdige — genstarter sikkert nu!")

        handover.rest(True)  # herfra begynder køen og planen ikke på noget nyt, som genstarten ville afbryde
        log_lines.append(f"[{time.strftime('%H:%M:%S')}] ✓ Docker-image bygget! Genstarter {CONTAINER_NAME}...")
        new_version = await asyncio.to_thread(_detect_local_src_version)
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
        while _current_job().get("status") == "restarting":  # lykkes det, lukkes denne udgave her
            await asyncio.sleep(2)
    except Exception as exc:
        log_lines.append(f"❌ Fejl: {exc}")
        _save("error", f"Opdatering fejlede: {exc}")
    finally:
        handover.rest(False)
        vm_inside.open_again()


async def start_hub_self_update(source: str = "auto", channel: str = "beta", restart_policy: str = "ask") -> dict[str, Any]:
    global _UPDATE_TASK
    cur = _read_status()
    if _UPDATE_TASK and not _UPDATE_TASK.done():
        return {"blocked": False, "active_agents": _get_active_agents(), "job": cur}
    policy = restart_policy if restart_policy in ("ask", "wait", "force") else "ask"
    active = _get_active_agents()
    if policy == "ask" and active and not await asyncio.to_thread(slots.supervised):
        return {"blocked": True, "active_agents": active, "job": cur}
    src = source if source in ("auto", "github", "local") else "auto"
    ch = "stable" if channel == "stable" else "beta"
    _UPDATE_TASK = asyncio.create_task(_run_self_update_worker(src, ch, "force" if policy == "force" else "wait"))
    await asyncio.sleep(0.05)
    return {"blocked": False, "active_agents": active, "job": _read_status()}


def force_restart_waiting_update() -> dict[str, Any]:
    global _FORCE_RESTART_NOW
    _FORCE_RESTART_NOW = True
    return get_update_job_status()


def cancel_waiting_update() -> dict[str, Any]:
    global _CANCEL_WAITING
    _CANCEL_WAITING = True
    return get_update_job_status()
