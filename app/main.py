from __future__ import annotations

import asyncio
import codecs
import fcntl
import hashlib
import json
import os
import re
import platform
import pty
import signal
import socket
import struct
import termios
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import psutil
from urllib.parse import quote
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field

from app import rooms

rooms.guard_live_data()  # før noget andet fra hubben hentes, så en prøvehub aldrig rører de rigtige data

from app.login_guard import guarded  # noqa: E402
from app.auth import (
    KNOWN_COOKIE,
    OwnPageOnly,
    WrongPassword,
    auth_problem,
    close_lines,
    devices,
    first_password,
    known_device,
    new_known,
    open_line,
    revoke_devices,
    local_username,
    is_direct_local,
    tailscale_login,
    SESSION_COOKIE,
    SESSION_TTL,
    change_password,
    create_session,
    ensure_auth_initialized,
    get_current_user,
    get_ws_user,
    relay_localhost_oauth_callback,
    revoke_session,
    validate_token,
    verify_credentials,
)
from app.chat_manager import (
    choice_of,
    fit_ultracode,
    CHAT_LOCK,
    cancel_and_wait,
    cancel_chat,
    create_chat,
    delete_chat,
    get_active_runs_summary,
    save_interrupted,
    stop_runs,
    delete_chat_project,
    export_chat_markdown,
    follow_run,
    get_active_run,
    get_model_catalog,
    get_upload_path,
    list_chat_projects,
    list_chats,
    load_chat,
    reorder_chat_projects,
    save_upload,
    stream_team_turn,
    update_chat_settings,
    upsert_chat_project,
)
from app import auth, headers, health, security_log, account_names, accounts, advisor, app_projects, backup, branch, browser_link, changes, chat_manager, claude_live, compact_advice, downloads, filer, gallery, guests, handover, links, listen, machines_api, media, ollama_manager, pictures, prefs, push, putaway, raad, ram_guard, reserve, reserve_api, reset_plan, rooms_api, search, secret_env, since, slim, speech, spoerg, sprog, static_cache, styring, tailscale_manager, todo, usb_link, vms, voice_worker, waiting, watch, welcome, working
from app.companion_manager import (
    close_logged_out,
    handle_companion_message,
    receive_companion_message,
    register_companion,
    unregister_companion,
)
from app.cli_manager import _UPDATE_JOBS, get_accounts_status, get_cli_status, start_cli_update
from app.history_manager import (
    auto_categorize_and_sync_all,
    auto_sync_latest_to_chats,
    import_history_item,
    import_recent_bulk,
    query_history,
    start_history_sync_loop,
    sync_chat_from_disk,
)
from app.skills_manager import delete_skill, list_skills, sync_skills_to_clis, upsert_skill
from app.usage_manager import forget as forget_usage, get_usage_overview
from app.scheduler_manager import (
    busy as scheduler_busy,
    delete_task as delete_scheduled_task,
    get_schedules,
    run_task_now,
    set_auto_backup,
    set_auto_update,
    set_enabled as set_scheduled_enabled,
    start_scheduler,
    upsert_task as upsert_scheduled_task,
)
from app.workspace_tools import (
    get_git_status,
    git_commit_and_push,
    list_directory_entries,
    list_mcp_servers,
    read_project_file,
    test_mcp_server,
)
from app.rc_manager import (
    _lock as rc_lock,
    trim_logs,
    boot_autostart_services,
    get_rc_logs,
    list_rc_services,
    set_rc_autostart,
    shutdown_rc_services,
    start_rc_watch,
    rc_terminal_command,
    restart_running_services,
    start_rc_service,
    stop_rc_service,
)
from app.self_update import (
    APP_VERSION,
    cancel_waiting_update,
    check_hub_update,
    force_restart_waiting_update,
    get_update_job_status,
    start_hub_self_update,
)
from app.session_manager import (
    presets,
    PREFIX,
    create_session as create_tmux_session,
    kill_session,
    list_projects,
    list_sessions,
    session_exists,
)

STATIC_DIR = Path(__file__).parent / "static"
HOME = str(Path.home())


def _page(text: str) -> str:
    """Siderne er skrevet med standardmappen. Har hubben en anden hjemmemappe, bruges den."""
    return text.replace("/home/aihub", HOME)


def _html(name: str, cache: str = "no-store") -> Response:
    content = static_cache.stamp_static(sprog.page((STATIC_DIR / name).read_text(encoding="utf-8")), STATIC_DIR)
    return Response(content=content, media_type="text/html; charset=utf-8", headers={"Cache-Control": cache})


BOOT_TIME = time.time()


async def _trim_logs_loop() -> None:
    while True:
        if handover.is_active():
            await asyncio.to_thread(trim_logs)
        await asyncio.sleep(900)


# --- Livsforløb. Under vagten (supervisor.py) kalder serve.py disse, ellers gør lifespan. ---

def prepare() -> None:
    """Det, der skal være klart, før siden kan svare. Må ikke røre agenter eller andet, som en ældre udgave stadig passer."""
    ensure_auth_initialized()


def _watch_memory() -> None:
    loop = asyncio.get_running_loop()

    def tidy() -> None:
        asyncio.run_coroutine_threadsafe(claude_live.close_spare(), loop)
        voice_worker.close()
        if ram_guard.supervised:
            asyncio.run_coroutine_threadsafe(asyncio.to_thread(rooms.close_unused), loop)

    def twice(event: dict[str, Any]) -> None:
        title = (load_chat(event["chat"]) or {}).get("title") if event["chat"] else ""
        asyncio.run_coroutine_threadsafe(push.tell(title or "AI CLI Hub", sprog.pick("Det er sket to gange: ", "This has happened twice: ") + ram_guard.text(event), f"lukket-{event['chat']}"), loop)

    ram_guard.start(handover.is_active, tidy, twice)


async def start_background(first: bool = True) -> None:
    """Alt det, kun den aktive udgave må gøre. `first`: containeren er lige startet."""
    sprog.begin()  # først her: under en opdatering skriver den gamle udgave stadig i de samme indstillinger
    await asyncio.to_thread(secret_env.scrub_tmux)  # før der startes nye agenter
    # Agenternes start kan vare flere sekunder, så resten venter ikke på den.
    agents = asyncio.create_task(asyncio.to_thread(boot_autostart_services))
    accounts.remember()
    start_scheduler()
    start_history_sync_loop()
    app.state.guest_task = asyncio.create_task(guests.sweep())
    tailscale_manager.start()
    claude_live.start()
    _watch_memory()
    try:
        await asyncio.to_thread(styring.offer_commands)
    except OSError as exc:
        print(f"[AI-CLI-Hub] Kommandoen pc: {exc}", flush=True)
    await usb_link.load()
    waiting.start()
    watch.start()
    reserve_api.start()
    app.state.trim_logs_task = asyncio.create_task(_trim_logs_loop())
    await machines_api.startup(first)
    app.state.vm_task = asyncio.create_task(machines_api.turn_off_unused())
    app.state.room_task = asyncio.create_task(rooms_api.watch())
    # Pre-warm tunge caches i baggrundstråd så første sidevisning er lynhurtig (<20ms)
    warm = [asyncio.create_task(asyncio.to_thread(get_model_catalog, False)), asyncio.create_task(get_usage_overview(force_refresh=False)),
            asyncio.create_task(asyncio.to_thread(voice_worker.first)), asyncio.create_task(asyncio.to_thread(search.refresh))]
    try:
        await agents
    except Exception as exc:
        print(f"[AI-CLI-Hub] Agenterne kunne ikke startes: {exc}", flush=True)
    start_rc_watch()
    await asyncio.gather(*warm, return_exceptions=True)


def busy_with() -> str:
    """Opgaver, der ikke kan gives videre til en anden udgave midt i det hele."""
    if vms.working():
        return "En testmaskine er ved at blive lavet eller ændret"
    if any(j.get("status") == "running" for j in _UPDATE_JOBS.values()):
        return "Et program er ved at blive opdateret"
    if _app_project_tasks:
        return "Et projekt er ved at blive oprettet"
    if usb_link.busy():
        return "En agent er ved at skrive til en USB-enhed"
    return ""


def release_agents() -> None:
    """Herefter må denne udgave ikke længere starte eller stoppe agenter. Venter, til det, der er i gang, er gjort færdigt."""
    with rc_lock:
        handover.set_active(False)


def has_runs() -> bool:
    return bool(get_active_runs_summary(False)) or claude_live.busy() or scheduler_busy()


async def stop_everything() -> None:
    # Browseren får at vide, at styringen slutter, og stemmeprogrammerne slipper hukommelsen. Fejler det, lukkes resten stadig.
    for close in (browser_link.notify_restarting, lambda: asyncio.to_thread(voice_worker.close), lambda: asyncio.to_thread(speech._reader.stop)):
        try:
            await close()
        except Exception as exc:
            print(f"[AI-CLI-Hub] Lukning: {exc!r}", flush=True)
    await watch.stop()
    await usb_link.hand_over()
    await asyncio.gather(stop_runs(), asyncio.to_thread(shutdown_rc_services))
    await claude_live.stop()
    await asyncio.to_thread(tailscale_manager.stop)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    prepare()
    await asyncio.to_thread(save_interrupted)
    await asyncio.to_thread(raad.tidy)
    task = asyncio.create_task(start_background())
    yield
    task.cancel()
    await stop_everything()


UPLOAD_MB, VOICE_MB = 50, 25
_display_lock = threading.Lock()

app = FastAPI(title="AI CLI Hub", version=APP_VERSION, lifespan=lifespan)


@app.middleware("http")
async def _no_stale_static_cache(request: Request, call_next):
    response = await call_next(request)
    cc = static_cache.cache_control(
        request.url.path,
        request.query_params.get("v"),
        response.status_code,
        STATIC_DIR,
    )
    if cc:
        response.headers["Cache-Control"] = cc
    return response


@app.get("/static/bundle.css")
async def static_bundle_css():
    content = static_cache.stamp_static(static_cache.bundle_css(STATIC_DIR), STATIC_DIR)
    return Response(content=content, media_type="text/css; charset=utf-8")


@app.get("/static/bundle.js")
async def static_bundle_js():
    return Response(content=static_cache.bundle_js(STATIC_DIR, HOME), media_type="application/javascript; charset=utf-8")


@app.get("/static/single/{name}")
async def static_single_js(name: str):
    content = static_cache.single_js(name, STATIC_DIR, HOME)
    if content is None:
        raise HTTPException(status_code=404, detail="Filen findes ikke")
    return Response(content=content, media_type="application/javascript; charset=utf-8")


@app.get("/static/manifest.json")
async def static_manifest():
    content = static_cache.stamp_static((STATIC_DIR / "manifest.json").read_text(encoding="utf-8"), STATIC_DIR)
    return Response(content=content, media_type="application/manifest+json; charset=utf-8")


@app.get("/static/story.css")
async def static_story_css():
    content = static_cache.stamp_static((STATIC_DIR / "story.css").read_text(encoding="utf-8"), STATIC_DIR)
    return Response(content=content, media_type="text/css; charset=utf-8")


# Efter en opdatering er vendor-mappen (skærm og terminal) en genvej til filerne i Docker-billedet. Den skal følges.
app.mount("/static", StaticFiles(directory=str(STATIC_DIR), follow_symlink=True), name="static")


# Telefoner leder også efter ikonet på disse faste adresser, når siden lægges på hjemmeskærmen.
@app.get("/apple-touch-icon.png", include_in_schema=False)
@app.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
@app.get("/apple-touch-icon-180x180.png", include_in_schema=False)
@app.get("/favicon.ico", include_in_schema=False)
async def touch_icon():
    return FileResponse(STATIC_DIR / "icon-180.png", media_type="image/png")


# --- Schemas ---

class LoginBody(BaseModel):
    username: str
    password: str


class PasswordBody(BaseModel):
    current_password: str
    new_password: str | None = None
    new_username: str | None = None


class OAuthCallbackBody(BaseModel):
    url: str


class CreateSessionBody(BaseModel):
    preset: str = "claude-primary"
    cwd: str | None = None
    title: str | None = None


class AutostartBody(BaseModel):
    enabled: bool


class CreateChatBody(BaseModel):
    title: str | None = None
    cwd: str | None = None
    provider: str = "claude-primary"
    model: str | None = None
    effort: str = "medium"
    mode: str = "auto"
    project_id: str = ""
    surface: str = "agent"
    ultracode: bool | str = False  # fra, eller hvor mange agenter (claude_live.SIZES)


class UpdateChatBody(BaseModel):
    title: str | None = None
    cwd: str | None = None
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    mode: str | None = None
    project_id: str | None = None
    surface: str | None = None
    pinned: bool | None = None
    ultracode: bool | str | None = None


class ChatMessageBody(BaseModel):
    prompt: str
    message_id: str | None = None
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    mode: str | None = None
    surface: str | None = None
    cwd: str | None = None
    skill_ids: list[str] = []
    attachments: list[dict[str, Any]] = []
    variant: dict[str, str] | None = None
    panel: list[str] | None = None
    pick: dict[str, str] | None = None
    ultracode: str | None = None  # kun når valget endnu ikke er gemt på samtalen
    spoken: bool | None = None  # sagt højt i stedet for skrevet
    advise: bool = False  # rådgiveren må se på den, før den sendes


class ChatProjectBody(BaseModel):
    id: str | None = None
    name: str
    icon: str = "📁"
    color: str = "#60a5fa"
    cwd: str = ""
    instructions: str = ""
    in_apps: bool = False


class AppSyncBody(BaseModel):
    enabled: bool


_app_project_tasks: set[asyncio.Task] = set()


class ChatProjectReorderBody(BaseModel):
    order: list[str]


class TeamAgentSpec(BaseModel):
    role: str
    provider: str
    model: str = ""
    mode: str = "auto"
    instructions: str = ""


class TeamRunBody(BaseModel):
    prompt: str
    strategy: str = "pipeline"
    cwd: str | None = None
    agents: list[TeamAgentSpec]
    attachments: list[dict[str, Any]] = []
    pick: dict[str, Any] | None = None


class GitCommitBody(BaseModel):
    cwd: str
    message: str
    push: bool = False


class AutoUpdateBody(BaseModel):
    enabled: bool
    hour: int = 4
    minute: int = 0


class AutoBackupBody(BaseModel):
    enabled: bool
    hour: int = 3
    minute: int = 30


class ScheduledTaskBody(BaseModel):
    id: str | None = None
    name: str
    prompt: str
    provider: str = "claude-primary"
    model: str = ""
    cwd: str = f"{HOME}/projects"
    hour: int = 7
    minute: int = 30
    enabled: bool = True
    repeat: str = "daily"
    days: list[int] = []
    every: int = 1
    date: str = ""
    same_chat: bool = False
    only_news: bool = False
    chat_id: str = ""
    mode: Literal["auto", "accept-edits", "plan", "manual"] | None = None
    surface: Literal["agent", "chat"] | None = None
    ultracode: str | None = None


class EnabledBody(BaseModel):
    enabled: bool


class SkillBody(BaseModel):
    id: str | None = None
    name: str
    slug: str | None = None
    description: str = ""
    prompt: str
    enabled: bool = True


class HistoryImportBody(BaseModel):
    uid: str


class HistoryBulkBody(BaseModel):
    source: str = "all"
    limit: int = 15


class HubUpdateBody(BaseModel):
    source: str = "auto"
    channel: str = "beta"
    restart_policy: str = "ask"
    confirm_rebuild: bool = False


# --- Root & Health ---

@app.get("/")
async def index():
    page = _page((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
    if not static_cache.bundling():
        page = static_cache.unbundle(page)
    content = static_cache.stamp_static(sprog.page(page), STATIC_DIR)
    return Response(content=content, media_type="text/html; charset=utf-8")


@app.get("/hurtig", include_in_schema=False)
async def quick_page():
    """Den lille spørgelinje, som computer-appen åbner fra sit ikon. Siden rummer ingen data og viser selv, om man er logget ind."""
    return _html("hurtig.html")


@app.get("/bakke", include_in_schema=False)
async def tray_page():
    """Den lille rude, som computer-appen viser ved højreklik på sit ikon. Heller ikke den rummer data."""
    return _html("bakke.html")


@app.get("/api/health")
async def api_health():
    # reserve: denne udgave venter selv på reserven ved start. Uden det må reserven ikke tage over af sig selv.
    return {"ok": True, "version": APP_VERSION, "uptime_s": int(time.time() - BOOT_TIME), **({"reserve": True} if reserve.config() else {})}


# --- Auth ---

@app.get("/api/auth/me")
def auth_me(request: Request):
    guest = guests.current(request)
    if guest:
        return {"authenticated": True, "username": guest["name"], "via_tailscale": False,
                "guest": {k: guest.get(k) for k in ("id", "level", "expires", "extend", "chat")} | {"room": (guest.get("room") or {}).get("name", "")}}
    problem = auth_problem()  # er login-filen ødelagt, skal siden sige det i stedet for bare at bede om en kode
    try:
        user = get_current_user(request)
        ts_login = tailscale_login(request)
        return {"authenticated": True, "username": user, "via_tailscale": bool(ts_login), "tailscale_login": ts_login,
                "local_username": user if problem else local_username(), "first_password": not problem and first_password(), **welcome.status()}
    except HTTPException:
        return {"authenticated": False, "username": None, "via_tailscale": False, **({"problem": problem} if problem else {})}


app.include_router(tailscale_manager.router)
app.include_router(ollama_manager.router)
app.include_router(push.router)
app.include_router(speech.router)
app.include_router(listen.router)
app.include_router(pictures.router)
app.include_router(search.router)
app.include_router(prefs.router)
app.include_router(links.router)
app.include_router(welcome.router)
app.include_router(branch.router)
app.include_router(since.router)
app.include_router(watch.router)
app.include_router(todo.router)
app.include_router(putaway.router)
app.include_router(working.router)
app.include_router(spoerg.router)
app.include_router(reset_plan.router)
app.include_router(reserve_api.router)
app.include_router(guests.router)
app.include_router(health.router)  # /api/health/full, kun ejeren
app.add_middleware(guests.GuestGate)
app.add_middleware(OwnPageOnly)  # gælder alt, også gæster
app.add_middleware(browser_link.HubMark)  # yderst, så også gæsternes svar får mærket


async def _give_cookie(request: Request, response: Response, name: str, value: str, age: int) -> None:
    is_https = await asyncio.to_thread(auth.is_https, request)  # kan spørge Tailscale
    response.set_cookie(key=name, value=value, max_age=age, httponly=True, samesite="lax", secure=is_https, path="/")


async def _remember_browser(request: Request, response: Response) -> None:
    """Browseren har været logget ind, så den har sin egen grænse for forkerte adgangskoder. Se login_guard.py."""
    value = request.cookies[KNOWN_COOKIE] if known_device(request) else new_known()
    await _give_cookie(request, response, KNOWN_COOKIE, value, 400 * 86400)


async def _close_logged_out() -> None:
    """Terminaler, skærme og computere, hvis login ikke gælder mere."""
    await usb_link.close_logged_out()  # først, så computeren når at få det at vide
    close_lines()
    await close_logged_out()


def _check_login(username: str, password: str) -> None:
    if not verify_credentials(username, password):
        raise WrongPassword(status_code=401, detail="Brugernavnet eller adgangskoden passer ikke. Prøv igen.")


class _SizeGate:
    """Stopper en for stor fil, mens den er på vej ind. Ellers ville den blive hentet helt, før størrelsen kunne ses."""
    ROOM = 1024 * 1024  # det, browseren selv lægger om filen

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        most = 0
        if scope["type"] == "http" and scope["method"] == "POST":
            most = VOICE_MB if path in ("/api/voice/transcribe", "/api/browser/voice") else UPLOAD_MB if re.fullmatch(r"/api/chats/[^/]+/upload", path) else 0
        if not most:
            return await self.app(scope, receive, send)
        limit = most * 1024 * 1024 + self.ROOM
        no = JSONResponse({"detail": f"Filen er større end {most} MB"}, status_code=413)
        said = dict(scope["headers"]).get(b"content-length", b"")
        if said.isdigit() and int(said) > limit:
            return await no(scope, receive, send)
        got, over = 0, False

        async def counted() -> dict[str, Any]:
            nonlocal got, over
            part = await receive()
            got += len(part.get("body") or b"")
            over = over or got > limit
            return {"type": "http.disconnect"} if over else part

        async def answer(message: dict[str, Any]) -> None:
            if not over:  # ellers kommer hubbens eget svar i stedet
                await send(message)

        try:
            await self.app(scope, counted, answer)
        except Exception:
            if not over:
                raise
        if over:
            await no(scope, receive, send)


app.add_middleware(_SizeGate)


# Svar pakkes med gzip (en stor samtale fylder ca. 2 MB rå og ca. 0,4 MB pakket). Live-streams, push-venten,
# websocket og backup-downloads springes over, så de ikke bliver holdt tilbage af komprimeringen.
_NO_GZIP = ("/stream", "/api/push/wait", "/ws", "/api/backup/download")


class _Gzip:
    def __init__(self, app):
        self.app = app
        self.gz = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] == "http" and not any(x in path for x in _NO_GZIP):
            return await self.gz(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(_Gzip)  # så alt, også svar fra gæster og omdirigeringer, bliver pakket
app.add_middleware(headers.SecurityHeaders)  # yderst: sikkerhedslinjer på alle svar


@app.exception_handler(filer.FilFejl)
async def _broken_file(_request: Request, exc: filer.FilFejl):
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.get("/api/filer")
def api_filer(_user: str = Depends(get_current_user)):
    """De filer med hubbens egne valg og lister, der er ødelagt, så siden kan sige det."""
    return {"broken": filer.broken()}


@app.post("/api/filer/{name}/forfra")
def api_filer_restart(name: str, _user: str = Depends(get_current_user)):
    try:
        filer.restart(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"broken": filer.broken()}


@app.post("/api/auth/login")
async def auth_login(body: LoginBody, request: Request, response: Response):
    await guarded(request, _check_login, body.username, body.password)
    before = request.cookies.get(SESSION_COOKIE)
    token = await asyncio.to_thread(create_session, body.username.strip(), request.headers.get("user-agent", ""))
    if await asyncio.to_thread(revoke_session, before):  # ellers stod browseren to gange på listen over enheder
        await _close_logged_out()
    await _give_cookie(request, response, SESSION_COOKIE, token, SESSION_TTL)
    await _remember_browser(request, response)
    return {"ok": True, "username": body.username.strip()}


@app.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    # Uden et gyldigt login er der intet at logge ud af, og så må kaldet ikke stoppe noget hos andre.
    if await asyncio.to_thread(revoke_session, request.cookies.get(SESSION_COOKIE)):
        await _remember_browser(request, response)
        await _close_logged_out()
        await browser_link.logged_out()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@app.post("/api/auth/password")
async def auth_change_password(body: PasswordBody, request: Request, response: Response, user: str = Depends(get_current_user)):
    inside = hashlib.sha256((request.cookies.get(SESSION_COOKIE) or user).encode()).hexdigest()
    await guarded(request, change_password, body.current_password, body.new_password, body.new_username, inside=inside)
    await _remember_browser(request, response)
    await _close_logged_out()
    await browser_link.logged_out(everything=True)
    return {"ok": True}


@app.get("/api/auth/devices")
def auth_devices(request: Request, _user: str = Depends(get_current_user)):
    return {"devices": devices(request.cookies.get(SESSION_COOKIE))}


@app.delete("/api/auth/devices")
@app.delete("/api/auth/devices/{device}")
async def auth_device_out(request: Request, device: str = "", _user: str = Depends(get_current_user)):
    """Logger én enhed ud, eller alle andre end den, der spørger."""
    n = await asyncio.to_thread(revoke_devices, request.cookies.get(SESSION_COOKIE), device)
    await _close_logged_out()
    return {"ok": True, "count": n}


@app.post("/api/auth/oauth-callback")
async def auth_oauth_callback(body: OAuthCallbackBody, user: str = Depends(get_current_user)):
    return await relay_localhost_oauth_callback(body.url, actor=user)


@app.get("/api/security/log")
async def api_security_log(limit: int = 100, _user: str = Depends(health._only_owner)):
    """Sikkerhedsloggen, nyeste først. Kun for ejeren."""
    return {"events": await asyncio.to_thread(security_log.recent, max(1, min(500, limit)))}


# --- System ---

def _system_stats() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(HOME)
    cpu_pct = psutil.cpu_percent(interval=0.1)
    load1, load5, load15 = os.getloadavg()
    return {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "cpu_count": os.cpu_count() or 1,
        "cpu_percent": round(cpu_pct, 1),
        "load": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "mem_total_gb": round(vm.total / (1024**3), 1),
        "mem_used_gb": round(vm.used / (1024**3), 1),
        "mem_percent": round(vm.percent, 1),
        "disk_total_gb": round(disk.total / (1024**3), 1),
        "disk_free_gb": round(disk.free / (1024**3), 1),
        "disk_percent": round(disk.percent, 1),
        "uptime_s": int(time.time() - BOOT_TIME),
        "connectivity": {},
        "presets": presets(),
    }


@app.get("/api/system")
async def system_info(request: Request, _user: str = Depends(get_current_user)):
    if guests.current(request):
        raise HTTPException(status_code=403, detail="Kun hubbens ejer")
    stats, checked = await asyncio.gather(asyncio.to_thread(_system_stats), links.check_all())
    stats["links"] = checked
    return stats


@app.get("/api/memory")
def memory_info(request: Request, _user: str = Depends(get_current_user)):
    if guests.current(request):
        raise HTTPException(status_code=403, detail="Kun hubbens ejer")
    return ram_guard.status()


# --- CLIs & Updates ---

@app.get("/api/clis")
async def api_clis(refresh: bool = False, _user: str = Depends(get_current_user)):
    return {"clis": await get_cli_status(force_refresh=refresh)}


@app.post("/api/clis/{cli_id}/update")
async def api_cli_update(cli_id: str, _user: str = Depends(get_current_user)):
    try:
        job = await start_cli_update(cli_id)
        return {"job": job}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/clis/update-all")
async def api_cli_update_all(_user: str = Depends(get_current_user)):
    jobs = {}
    for cid in ("claude", "codex", "agy", "grok"):
        if accounts.family_paused(cid):
            continue
        try:
            jobs[cid] = await start_cli_update(cid)
        except Exception as exc:
            jobs[cid] = {"status": "error", "output": str(exc)}
    return {"jobs": jobs}


# --- AI CLI Hub Self-Update ---

@app.get("/api/hub/update")
async def api_hub_update_check(
    refresh: bool = False,
    channel: str | None = None,
    _user: str = Depends(get_current_user),
):
    return await asyncio.to_thread(check_hub_update, refresh, channel or prefs.update_channel())


@app.post("/api/hub/update")
async def api_hub_update_start(body: HubUpdateBody, _user: str = Depends(get_current_user)):
    return await start_hub_self_update(
        source=body.source,
        channel=body.channel,
        restart_policy=body.restart_policy,
        confirm_rebuild=body.confirm_rebuild,
    )


@app.post("/api/hub/update/force-restart")
async def api_hub_update_force_restart(_user: str = Depends(get_current_user)):
    return force_restart_waiting_update()


@app.post("/api/hub/update/cancel")
async def api_hub_update_cancel(_user: str = Depends(get_current_user)):
    return cancel_waiting_update()


@app.get("/api/hub/update/status")
async def api_hub_update_status(_user: str = Depends(get_current_user)):
    return get_update_job_status()


# --- Accounts & Login ---

@app.get("/api/accounts")
def api_accounts(_user: str = Depends(get_current_user)):
    if accounts.remember():  # der er logget ind fra en terminal
        _accounts_changed()
    # Pladser, ingen har brugt, og fjernede konti er ikke med.
    return {"accounts": [*(a for a in get_accounts_status() if a.get("listed", True)), *_ollama_row()]}


def _ollama_row() -> list[dict[str, Any]]:
    conf = ollama_manager.config()
    if not conf.get("url"):
        return []
    paused = bool(conf.get("paused"))
    return [{"id": "ollama", "cli": "ollama", "name": account_names.full("Ollama", "ollama"), "own_name": account_names.own("ollama"),
             "who": re.sub(r"^https?://", "", conf["url"]), "color": "#e5e7eb", "logged_in": True, "paused": paused, "listed": True, "detail": "Sat på pause" if paused else ""}]


class AccountNameBody(BaseModel):
    name: str = Field("", max_length=24)


@app.put("/api/accounts/{account_id}/name")
def api_account_name(account_id: str, body: AccountNameBody, _user: str = Depends(get_current_user)):
    if not account_names.known(account_id):
        raise HTTPException(status_code=404, detail="Ukendt konto")
    _name_account(account_id, body.name)
    return {"ok": True}


def _name_account(account_id: str, name: str) -> None:
    name = account_names.clean(name)
    if account_names.taken(account_id, name):
        raise HTTPException(status_code=409, detail="Du har allerede en konto med det navn. Vælg et andet.")
    account_names.rename(account_id, name)
    _accounts_changed()


def _accounts_changed() -> None:
    forget_usage()
    chat_manager.rebuild_catalog()


class NewAccountBody(BaseModel):
    provider: str = Field(max_length=30)


@app.post("/api/accounts")
def api_account_add(body: NewAccountBody, _user: str = Depends(get_current_user)):
    """Gør en plads klar. Kontoen kommer først på listerne, når der er logget ind på den."""
    try:
        made = accounts.add(body.provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"id": "codex-1" if made == "codex" else made}


def _in_use(pid: str) -> str:
    """Hvorfor kontoen ikke kan fjernes lige nu. Tom, når den kan."""
    if any(r.get("provider") == pid for r in chat_manager.get_active_runs_summary()):
        return "Kontoen er i gang med at svare. Vent, til den er færdig, eller stop svaret først."
    if names := [f"»{t['name']}«" for t in get_schedules()["tasks"] if t.get("enabled") and accounts.key(t.get("provider")) == pid]:
        return f"Kontoen bruges af {'den planlagte opgave' if len(names) == 1 else 'de planlagte opgaver'} {', '.join(names[:3])}{' og flere' if len(names) > 3 else ''}. Vælg en anden konto under Planlagt, eller slå {'den' if len(names) == 1 else 'dem'} fra først."
    if any(r["running"] and r["hub_account"] == pid for r in list_rc_services()):
        return "Der kører agenter til Claude-appen med kontoen. Stop dem først under Remote Control."
    # Et program, der stadig er åbent, kan skrive sit login ned igen.
    if open_ := [f"»{s['title']}«" for s in list_sessions() if s.get("kind") != "login" and accounts.key(s.get("preset")) == pid]:
        return f"Kontoen er åben i {'terminalen' if len(open_) == 1 else 'terminalerne'} {', '.join(open_[:3])}. Luk {'den' if len(open_) == 1 else 'dem'} først under Terminal."
    return ""


class AccountPauseBody(BaseModel):
    paused: bool


@app.put("/api/accounts/{account_id}/pause")
async def api_account_pause(account_id: str, body: AccountPauseBody, _user: str = Depends(get_current_user)):
    """Sætter en konto på pause eller genoptager den igen. Loginnet bevares, men i resten af hubben skjules den helt."""
    pid = accounts.key(account_id)
    if pid == "ollama":
        if not ollama_manager.config().get("url"):
            raise HTTPException(status_code=404, detail="Ollama er ikke forbundet.")
        await asyncio.to_thread(ollama_manager.set_paused, body.paused)
    else:
        acc = accounts.get(pid)
        if not acc or acc.get("removed"):
            raise HTTPException(status_code=404, detail="Ukendt konto.")
        await asyncio.to_thread(accounts.set_paused, pid, body.paused)
        if body.paused:
            await claude_live.leave(pid)
            for svc in await asyncio.to_thread(list_rc_services):
                if svc.get("running") and svc.get("hub_account") == pid:
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(stop_rc_service, svc["id"])
    await asyncio.to_thread(_accounts_changed)
    if not body.paused:
        waiting.wake()
    return {"ok": True, "paused": bool(body.paused)}


@app.delete("/api/accounts/{account_id}")
async def api_account_remove(account_id: str, _user: str = Depends(get_current_user)):
    pid = accounts.key(account_id)
    acc = accounts.get(pid)
    if pid == "ollama" and not ollama_manager.config().get("url") or pid != "ollama" and (not acc or acc.get("removed")):
        raise HTTPException(status_code=404, detail="Kontoen er allerede fjernet.")
    why = await asyncio.to_thread(_in_use, pid)
    if pid == "ollama" and not why:
        await asyncio.to_thread(ollama_manager.disconnect)
        return {"ok": True}
    if not why and await claude_live.leave(pid):
        why = "Kontoen arbejder stadig i baggrunden. Vent, til den er færdig, eller stop den først."
    if why:
        raise HTTPException(status_code=409, detail=why)
    for s in await asyncio.to_thread(list_sessions):
        if s.get("kind") == "login" and accounts.key(s.get("account")) == pid:
            await asyncio.to_thread(kill_session, s["id"])
    try:
        await asyncio.to_thread(accounts.remove, pid)
    except OSError:
        raise HTTPException(status_code=500, detail="Kontoen kunne ikke fjernes helt. Se efter, om disken er fuld eller låst.")
    account_names.rename(pid, "")
    await asyncio.to_thread(_accounts_changed)
    return {"ok": True}


# --- Projects & Terminal Sessions ---

@app.get("/api/projects")
async def api_projects(_user: str = Depends(get_current_user)):
    return {"projects": await asyncio.to_thread(list_projects)}


@app.get("/api/sessions")
async def api_sessions(_user: str = Depends(get_current_user)):
    return {"sessions": await asyncio.to_thread(list_sessions)}


@app.post("/api/sessions")
async def api_create_session(body: CreateSessionBody, _user: str = Depends(get_current_user)):
    try:
        sess = await asyncio.to_thread(create_tmux_session, preset=body.preset, cwd=body.cwd, title=body.title)
        return {"session": sess}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.delete("/api/sessions/{sid}")
async def api_delete_session(sid: str, _user: str = Depends(get_current_user)):
    if not await asyncio.to_thread(kill_session, sid):
        raise HTTPException(status_code=400, detail="Ugyldigt session-ID")
    return {"ok": True}


# --- Remote Control Services ---

@app.get("/api/rc")
async def api_rc_list(_user: str = Depends(get_current_user)):
    return {"services": await asyncio.to_thread(list_rc_services)}


@app.post("/api/rc/restart-all")
async def api_rc_restart_all(_user: str = Depends(get_current_user)):
    return await asyncio.to_thread(restart_running_services)


@app.post("/api/rc/{service_id}/start")
async def api_rc_start(service_id: str, _user: str = Depends(get_current_user)):
    try:
        return await asyncio.to_thread(start_rc_service, service_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/rc/{service_id}/stop")
async def api_rc_stop(service_id: str, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(stop_rc_service, service_id)


@app.post("/api/rc/{service_id}/autostart")
async def api_rc_autostart(service_id: str, body: AutostartBody, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(set_rc_autostart, service_id, body.enabled)


@app.post("/api/rc/{service_id}/terminal")
async def api_rc_terminal(service_id: str, _user: str = Depends(get_current_user)):
    try:
        title, cmd = await asyncio.to_thread(rc_terminal_command, service_id)
        return {"session": await asyncio.to_thread(lambda: create_tmux_session(preset="bash", title=title, custom_cmd=cmd))}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/rc/{service_id}/logs")
async def api_rc_logs(service_id: str, _user: str = Depends(get_current_user)):
    return {"logs": get_rc_logs(service_id)}


# --- Chat Agent & Models ---

@app.get("/api/chat/models")
async def api_chat_models(refresh: bool = False, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(get_model_catalog, refresh)


@app.get("/api/chats")
async def api_chats_list(request: Request, have: str = "", _user: str = Depends(get_current_user)):
    chats = guests.may_see(request, prefs.decorate(await asyncio.to_thread(list_chats)))
    sig = hashlib.md5(json.dumps(chats).encode()).hexdigest()
    # Har siden allerede listen, sendes den ikke igen. Der spørges hvert halvandet sekund.
    busy = {} if guests.current(request) else {"working": await asyncio.to_thread(working.count), "at_work": working.by_chat(), "watch": await asyncio.to_thread(watch.summary_count), "memory": ram_guard.notice()}
    return {"chats": None if have == sig else chats, "sig": sig, "version": APP_VERSION, "prefs": prefs.rev(), **busy}


@app.post("/api/chats/auto-categorize")
async def api_chats_auto_categorize(recategorize_all: bool = False, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(auto_categorize_and_sync_all, 300, recategorize_all)


@app.post("/api/chats")
async def api_chats_create(body: CreateChatBody, request: Request, _user: str = Depends(get_current_user)):
    chat = create_chat(
        title=body.title,
        cwd=body.cwd,
        provider=body.provider,
        model=body.model,
        effort=body.effort,
        mode=body.mode,
        project_id=body.project_id,
        surface=body.surface,
        ultracode=body.ultracode,
    )
    guests.created(request, chat["id"])
    return {"chat": chat}


def _count_pick(chat_id: str, body: ChatMessageBody) -> None:
    what, many = (body.provider or "", body.model or "", body.surface or ""), None  # kan det ikke vælges her, siger valget intet om Ultracode
    if fit_ultracode(*what, True):
        many = fit_ultracode(*what, (load_chat(chat_id) or {}).get("ultracode") if body.ultracode is None else body.ultracode)
    prefs.count_pick(body.provider or "", body.model or "", body.effort or "", many)


@app.get("/api/chats/{chat_id}/stream")
async def api_chats_stream(chat_id: str, _user: str = Depends(get_current_user)):
    return StreamingResponse(follow_run(chat_id), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chats/{chat_id}/queue")
async def api_chats_queue_add(chat_id: str, body: ChatMessageBody, request: Request, first: bool = False, _user: str = Depends(get_current_user)):
    if not body.prompt.strip() and not body.attachments:
        raise HTTPException(status_code=400, detail="Besked må ikke være tom")

    def add() -> list[dict[str, Any]] | None:
        with CHAT_LOCK:  # samtalen må ikke blive slettet imellem de to
            putaway.wake(chat_id)
            data = {**body.model_dump(), "guest": guests.sender(request)}
            if body.advise and body.message_id and not guests.current(request) and advisor.wanted(load_chat(chat_id) or {}, data):
                data["advice"] = {"state": "think", "until": time.time() + advisor.THINK_S}
                line = waiting.add(chat_id, data, first)
                asked.append(any(q["id"] == body.message_id for q in line or []))
                return line
            return waiting.add(chat_id, data, first)

    asked: list[bool] = []
    try:
        line = await asyncio.to_thread(add)
        if any(asked):
            advisor.begin(chat_id, body.message_id or "")
        if not guests.current(request):
            await asyncio.to_thread(_count_pick, chat_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if line is None:
        raise HTTPException(status_code=404, detail="Chat findes ikke")
    if body.ultracode is not None and (chat := await asyncio.to_thread(load_chat, chat_id)):
        claude_live.set_choice(chat_id, str(chat.get("provider") or ""), *await asyncio.to_thread(choice_of, chat))
    return {"queue": line}


@app.get("/api/chats/{chat_id}/queue")
async def api_chats_queue_get(chat_id: str, _user: str = Depends(get_current_user)):
    return {"queue": (await asyncio.to_thread(load_chat, chat_id) or {}).get("queue") or []}


@app.delete("/api/chats/{chat_id}/queue/{message_id}")
async def api_chats_queue_remove(chat_id: str, message_id: str, _user: str = Depends(get_current_user)):
    item = await waiting.remove(chat_id, message_id)
    if not item:
        raise HTTPException(status_code=409, detail="Beskeden er allerede sendt")
    return {"item": item}


@app.post("/api/chats/{chat_id}/queue/{message_id}/now")
async def api_chats_queue_now(chat_id: str, message_id: str, _user: str = Depends(get_current_user)):
    try:
        sent = await waiting.send_now(chat_id, message_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not sent:
        raise HTTPException(status_code=409, detail="Beskeden er allerede sendt")
    return {"ok": True}


class MoveBody(BaseModel):
    provider: str
    model: str = ""
    effort: str = ""


@app.post("/api/chats/{chat_id}/queue/{message_id}/move")
def api_chats_queue_move(chat_id: str, message_id: str, body: MoveBody, _user: str = Depends(get_current_user)):
    known = next((p for p in get_model_catalog()["providers"] if p["id"] == body.provider and p.get("connected")), None)
    if not known:
        raise HTTPException(status_code=400, detail="Der er ikke logget ind på den agent")
    line = waiting.move(chat_id, message_id, body.provider, body.model or known.get("default_model") or "", body.effort or known.get("default_effort") or "")
    if line is None:
        raise HTTPException(status_code=409, detail="Beskeden er allerede sendt")
    return {"queue": line}


@app.get("/api/chats/{chat_id}")
async def api_chats_get(chat_id: str, request: Request, have: str = "", following: bool = False, light: bool = False, _user: str = Depends(get_current_user)):
    try:
        chat = await asyncio.to_thread(load_chat, chat_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not chat:
        raise HTTPException(status_code=404, detail="Chat findes ikke")
    chat = await asyncio.to_thread(lambda c: branch.settle(raad.settle(c)), await asyncio.to_thread(sync_chat_from_disk, chat))
    active = get_active_run(chat_id)
    there = None if active else waiting.busy_in_app(chat, await asyncio.to_thread(claude_live.working_elsewhere))
    if there:
        # Claude-appen eller en terminal er i gang med samtalen. Trinene kommer med fra samtalens fil.
        msgs = chat.get("messages") or []
        asked = next((m for m in reversed(msgs) if m.get("role") == "user"), {})
        open_step = next((s for s in reversed(msgs[-1].get("work") or [] if msgs else []) if not s.get("done")), None)
        active = {
            "provider": chat.get("provider", ""), "model": chat.get("model", ""), "mode": chat.get("mode", "auto"), "external": True,
            "started_at": asked.get("created_at") or time.time(), "status": flow.words(open_step) if open_step else "Tænker...",
            "thinking": "", "phases": [], "tasks": [], "parts": [], "partial_text": "",
        }
    if not active and chat.get("source_path"):
        try:
            sp = Path(chat["source_path"])
            msgs = chat.get("messages") or []
            if sp.is_file() and msgs and msgs[-1].get("role") == "user":
                age = time.time() - sp.stat().st_mtime
                if age < 25:
                    active = {
                        "provider": chat.get("provider", ""),
                        "model": chat.get("model", ""),
                        "mode": chat.get("mode", "auto"),
                        "started_at": sp.stat().st_mtime,
                        "status": "Arbejder på svar...",
                        "external": True,
                        "parts": [],
                        "thinking": "",
                        "phases": [{
                            "key": "analyze",
                            "icon": "🔎",
                            "title": "Arbejder i baggrunden",
                            "done": False,
                            "items": [],
                        }],
                        "tasks": [],
                        "partial_text": "",
                    }
        except OSError:
            pass
    if following and active and not active.get("external"):
        active = {**active, "parts": [], "tasks": [], "phases": [], "thinking": "", "partial_text": ""}  # siden får selve svaret direkte
    msgs = chat.get("messages") or []
    last = msgs[-1] if msgs else {}
    sig = "-".join(str(x) for x in (
        chat.get("updated_at"), len(msgs), last.get("id"), len(str(last.get("content") or "")), len(last.get("work") or []),
        sum(1 for w in last.get("work") or [] if w.get("done")), "/".join(q["id"] + str(bool(q.get("error"))) + str(bool(q.get("hold"))) + (q.get("advice") or {}).get("state", "") for q in chat.get("queue") or []), chat.get("title"), chat.get("rev"),
        chat.get("provider"), chat.get("model"), chat.get("effort"), chat.get("ultracode"),  # kan skiftes to gange i samme sekund
        chat.get("deleted") or 0, chat.get("archived") or 0,
    ))
    # Har siden allerede samtalen, sendes den ikke igen. Der spørges hvert halvandet sekund.
    asks = spoerg.view(chat_id)
    quiet = active or asks or guests.current(request) or chat_id in claude_live.at_work()
    if have and have == sig:
        chat_out = None
    else:
        chat_out = await asyncio.to_thread(slim.light, chat) if light else chat
    # Det levende (svaret i gang og spørgsmålene) kopieres her, for det kan ændre sig imens. Selve samtalen er vores egen.
    rest = jsonable_encoder({"sig": sig, "active_run": active, "asks": asks, "tip": None if quiet else compact_advice.for_chat(chat, time.time())})
    # En stor samtale tager over 100 ms at pakke til JSON. Det sker i en tråd, så andre kald ikke står stille imens.
    return await asyncio.to_thread(JSONResponse, {"chat": chat_out, **rest})


@app.post("/api/chats/{chat_id}/compact-no")
def api_chats_compact_no(chat_id: str, _user: str = Depends(get_current_user)):
    """»Ikke nu«. Gemmes på samtalen, så der heller ikke spørges på de andre enheder."""
    with chat_manager.CHAT_LOCK:
        no = compact_advice.refused(load_chat(chat_id) or {}, time.time())
        if no:
            chat_manager.save_changes(chat_id, {"compact_no": no})
    return {"ok": True}


@app.patch("/api/chats/{chat_id}")
async def api_chats_patch(chat_id: str, body: UpdateChatBody, _user: str = Depends(get_current_user)):
    try:
        chat = update_chat_settings(
            chat_id,
            title=body.title,
            cwd=body.cwd,
            provider=body.provider,
            model=body.model,
            effort=body.effort,
            mode=body.mode,
            project_id=body.project_id,
            surface=body.surface,
            pinned=body.pinned,
            ultracode=body.ultracode,
        )
        if body.mode is not None:
            spoerg.choose(chat_id, str(chat.get("mode") or "auto"))
        if body.model or body.effort is not None or body.ultracode is not None:
            claude_live.set_choice(chat_id, str(chat.get("provider") or ""), *await asyncio.to_thread(choice_of, chat))
        return {"chat": chat}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/chats/{chat_id}")
async def api_chats_delete(chat_id: str, now: int = 0, _user: str = Depends(get_current_user)):
    try:
        return await putaway.delete(chat_id, now)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/chats/{chat_id}/cancel")
async def api_chats_cancel(chat_id: str, _user: str = Depends(get_current_user)):
    return {"cancelled": await cancel_and_wait(chat_id)}


@app.post("/api/voice/ready")
async def api_voice_ready(_user: str = Depends(get_current_user)):
    voice_worker.ready()
    return {"ok": True}


@app.get("/api/voice/status")
async def api_voice_status(_user: str = Depends(health._only_owner)):
    return await asyncio.to_thread(voice_worker.status)


@app.post("/api/voice/transcribe")
async def api_voice_transcribe(
    file: UploadFile = File(...),
    language: str = "da",
    talk: bool = False,
    final: bool = False,
    before: str = Form(""),
    _user: str = Depends(get_current_user),
):
    if (file.size or 0) > VOICE_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Lydoptagelse er større end {VOICE_MB} MB")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Ingen lyd modtaget")
    name = file.filename or "voice.webm"
    better = listen.ready()  # det færdige stykke kan skrives bedre end det, der vises undervejs
    if final and (text := await listen.write(data, name)):
        return {"text": speech.heard(text), "better": True}
    try:
        result = {**await asyncio.to_thread(voice_worker.transcribe, data, name, language, before[-300:], listen.words()), "better": better}
        return {**result, "text": speech.heard(result["text"])}  # også diktat: Whisper finder ord i stilhed
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Transskription fejlede: {exc}")


@app.post("/api/chats/{chat_id}/upload")
async def api_chats_upload(
    chat_id: str,
    file: UploadFile = File(...),
    _user: str = Depends(get_current_user),
):
    if (file.size or 0) > UPLOAD_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Fil er større end {UPLOAD_MB} MB")
    data = await file.read()
    try:
        saved = await asyncio.to_thread(save_upload, chat_id, file.filename or "upload.bin", data)
        return {"attachment": saved}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/chats/{chat_id}/files/{filename}")
async def api_chats_file(chat_id: str, filename: str, _user: str = Depends(get_current_user)):
    try:
        path = get_upload_path(chat_id, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Fil findes ikke")
    headers = {"X-Content-Type-Options": "nosniff"}
    if path.suffix.lower() != ".pdf":
        headers["Content-Security-Policy"] = "sandbox"  # scripts i en vedhæftet fil må ikke kunne styre hubben
    return FileResponse(path, headers=headers)


@app.post("/api/chats/{chat_id}/message")
async def api_chats_message(chat_id: str, body: ChatMessageBody, request: Request, _user: str = Depends(get_current_user)):
    if not body.prompt.strip() and not body.attachments:
        raise HTTPException(status_code=400, detail="Besked må ikke være tom")
    await asyncio.to_thread(putaway.check, chat_id)
    if not guests.current(request):
        await asyncio.to_thread(_count_pick, chat_id, body)
    gen = raad.turn(
        chat_id,
        body.prompt,
        body.panel,
        provider=body.provider,
        model=body.model,
        effort=body.effort,
        mode=body.mode,
        cwd=body.cwd,
        skill_ids=body.skill_ids,
        attachments=body.attachments,
        surface=body.surface,
        message_id=body.message_id,
        variant=body.variant,
        pick=body.pick,
        spoken=bool(body.spoken),
        ultracode=body.ultracode,
        guest=guests.sender(request),
    )
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- Skills ---

@app.get("/api/skills")
def api_skills_list(_user: str = Depends(get_current_user)):
    return {"skills": list_skills()}


@app.post("/api/skills")
def api_skills_upsert(body: SkillBody, _user: str = Depends(get_current_user)):
    skill = upsert_skill(
        name=body.name,
        prompt=body.prompt,
        description=body.description,
        slug=body.slug,
        skill_id=body.id,
        enabled=body.enabled,
    )
    return {"skill": skill}


@app.delete("/api/skills/{skill_id}")
def api_skills_delete(skill_id: str, _user: str = Depends(get_current_user)):
    return {"ok": delete_skill(skill_id)}


@app.post("/api/skills/sync")
def api_skills_sync(_user: str = Depends(get_current_user)):
    return {"synced": sync_skills_to_clis()}


# --- Usage & Subscriptions ---

@app.get("/api/usage")
async def api_usage(refresh: bool = False, _user: str = Depends(get_current_user)):
    return reset_plan.decorate(await get_usage_overview(force_refresh=refresh))


# --- Unified Conversation History (Claude, Codex, Antigravity) ---

@app.get("/api/history")
async def api_history(
    source: str = "all",
    q: str = "",
    limit: int = 80,
    refresh: bool = False,
    _user: str = Depends(get_current_user),
):
    return await asyncio.to_thread(query_history, source, q, limit, refresh)


@app.post("/api/history/import")
async def api_history_import(body: HistoryImportBody, _user: str = Depends(get_current_user)):
    try:
        chat = await asyncio.to_thread(import_history_item, body.uid)
        return {"chat": chat}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/history/import-recent")
async def api_history_import_recent(body: HistoryBulkBody, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(import_recent_bulk, body.source, max(1, min(50, body.limit)))


# --- Import & Eksport af eksterne chats (Claude, ChatGPT, Gemini, Markdown & andre maskiner) ---

class PasteImportBody(BaseModel):
    text: str
    title: str = ""
    project_id: str = ""


@app.get("/api/import/status")
async def api_import_status(_user: str = Depends(health._only_owner)):
    from app import chat_import, machine_sync

    st = await asyncio.to_thread(chat_import.get_status)
    machines = await asyncio.to_thread(machine_sync.eligible_machines)
    return {**st, "eligible_machines": machines}


@app.post("/api/import/preview")
async def api_import_preview(file: UploadFile = File(...), _user: str = Depends(health._only_owner)):
    from app import chat_import

    raw = await file.read()
    if len(raw) > 200 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Filen er for stor (højst 200 MB)")
    try:
        return await asyncio.to_thread(chat_import.preview_export, file.filename or "export.json", raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Kunne ikke læse filen: {exc}")


@app.post("/api/import/upload")
async def api_import_upload(
    file: UploadFile = File(...),
    limit: int = Form(300),
    query: str = Form(""),
    project_id: str = Form(""),
    _user: str = Depends(health._only_owner),
):
    from app import chat_import

    raw = await file.read()
    if len(raw) > 200 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Filen er for stor (højst 200 MB)")
    try:
        return await asyncio.to_thread(chat_import.import_export, file.filename or "export.json", raw, limit, query, project_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Importen mislykkedes: {exc}")


@app.post("/api/import/text")
async def api_import_text(body: PasteImportBody, _user: str = Depends(health._only_owner)):
    from app import chat_import

    try:
        return await asyncio.to_thread(chat_import.import_pasted_text, body.text, body.title, body.project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/import/sync-machines")
async def api_import_sync_machines(_user: str = Depends(health._only_owner)):
    from app import machine_sync

    synced = await asyncio.to_thread(machine_sync.sync_all_machines, True)
    auto = await asyncio.to_thread(auto_sync_latest_to_chats, 300, True)
    return {**synced, **auto}


@app.get("/api/chats/{chat_id}/export")
async def api_chat_export(chat_id: str, fmt: str = "md", _user: str = Depends(health._only_owner)):
    from app import chat_import

    chat = await asyncio.to_thread(load_chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Samtalen findes ikke")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(chat.get("title") or "samtale").strip()).strip("-")[:60] or "samtale"
    if fmt == "json":
        payload = json.dumps(chat, indent=2, ensure_ascii=False).encode("utf-8")
        return Response(payload, media_type="application/json; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{safe_name}.json"'})
    md = await asyncio.to_thread(chat_import.export_chat_markdown, chat)
    return Response(md.encode("utf-8"), media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{safe_name}.md"'})


# --- Desktop App Downloads (macOS & Windows) ---

@app.get("/download/{platform_name}", include_in_schema=False)
async def download_page(platform_name: str):
    if platform_name not in downloads.PLATFORMS:
        raise HTTPException(status_code=404, detail="Ukendt system")
    return _html("download.html", "no-cache")


@app.get("/api/downloads/{platform_name}/status")
async def api_download_status(platform_name: str, _user: str = Depends(get_current_user)):
    try:
        return await asyncio.to_thread(downloads.status, platform_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/downloads/{platform_name}")
async def api_download_desktop(platform_name: str, _user: str = Depends(get_current_user)):
    f = await asyncio.to_thread(downloads.file_for, {"mac": "mac-arm64"}.get(platform_name, platform_name))
    if not f:
        return RedirectResponse(f"../../download/{platform_name}" if platform_name in downloads.PLATFORMS else "../../")
    media = "application/x-apple-diskimage" if f.suffix.lower() == ".dmg" else "application/octet-stream"
    return FileResponse(f, filename=f.name, media_type=media)


# --- Chat Projects (Workspaces / Folders) ---

@app.get("/api/chat-projects")
async def api_chat_projects_list(_user: str = Depends(get_current_user)):
    return {"projects": list_chat_projects()}


@app.post("/api/chat-projects")
async def api_chat_projects_upsert(body: ChatProjectBody, _user: str = Depends(get_current_user)):
    share = body.in_apps and not body.id
    if share:
        body.name = app_projects.clean_name(body.name) or "Nyt projekt"
        # Hvert projekt får sin egen mappe, ellers ville alle projekter i Claude pege på den samme.
        if not body.cwd or Path(body.cwd) == app_projects.PROJECTS_DIR:
            body.cwd = str(app_projects.folder_for(body.name))
        elif not Path(body.cwd).is_dir():
            raise HTTPException(status_code=400, detail=f"Mappen findes ikke: {body.cwd}")
    proj = upsert_chat_project(
        name=body.name,
        icon=body.icon,
        color=body.color,
        cwd=body.cwd,
        instructions=body.instructions,
        project_id=body.id,
    )
    if share:
        task = asyncio.create_task(asyncio.to_thread(app_projects.create_in_apps, dict(proj)))
        _app_project_tasks.add(task)
        task.add_done_callback(_app_project_tasks.discard)
    return {"project": proj}


@app.get("/api/app-sync")
async def api_app_sync(_user: str = Depends(get_current_user)):
    return claude_live.overview()


@app.put("/api/app-sync")
async def api_app_sync_set(body: AppSyncBody, _user: str = Depends(get_current_user)):
    await claude_live.set_enabled(body.enabled)
    return claude_live.overview()


@app.post("/api/display")
def api_display(body: dict[str, int], request: Request, _user: str = Depends(get_current_user)):
    """Skærmens mål fra en telefon (kun tal), så en forkert højde kan findes."""
    path = downloads.DATA_DIR / "display.json"
    row = {k[:12]: v for k, v in list(body.items())[:16]}
    with _display_lock:
        try:
            rows = json.loads(path.read_text())
            assert isinstance(rows, list)
        except (OSError, ValueError, AssertionError):
            rows = []
        tmp = path.with_name(f"display.{os.getpid()}.tmp")  # byttes ind på én gang, så filen aldrig er halv
        tmp.write_text(json.dumps([*rows[-19:], row | {"at": int(time.time()), "version": APP_VERSION}]))
        tmp.replace(path)
    return {"ok": True}


@app.put("/api/chat-projects/reorder")
async def api_chat_projects_reorder(body: ChatProjectReorderBody, _user: str = Depends(get_current_user)):
    return {"projects": reorder_chat_projects(body.order)}


@app.delete("/api/chat-projects/{project_id}")
async def api_chat_projects_delete(project_id: str, _user: str = Depends(get_current_user)):
    return {"ok": delete_chat_project(project_id)}


# --- Flere agenter på samme opgave ---

@app.post("/api/chats/{chat_id}/team")
async def api_chat_team(chat_id: str, body: TeamRunBody, _user: str = Depends(get_current_user)):
    if not body.prompt.strip() or not body.agents:
        raise HTTPException(status_code=400, detail="Angiv opgave og mindst én agent")
    await asyncio.to_thread(putaway.check, chat_id)  # en slettet samtale må ikke få nye svar
    if chat := await asyncio.to_thread(load_chat, chat_id):
        await asyncio.to_thread(raad.settle, chat)
    gen = stream_team_turn(
        chat_id=chat_id,
        task_prompt=body.prompt,
        agents=[a.model_dump() for a in body.agents],
        strategy=body.strategy,
        cwd=body.cwd,
        attachments=body.attachments,
        pick=body.pick,
    )
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- Git & Workspace Panel ---

@app.get("/api/git/status")
async def api_git_status(cwd: str, _user: str = Depends(get_current_user)):
    return await asyncio.to_thread(get_git_status, cwd)


@app.post("/api/git/commit")
async def api_git_commit(body: GitCommitBody, _user: str = Depends(get_current_user)):
    try:
        return await asyncio.to_thread(git_commit_and_push, body.cwd, body.message, body.push)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- MCP Control Panel ---

@app.get("/api/mcp")
async def api_mcp_list(_user: str = Depends(get_current_user)):
    return {"servers": await asyncio.to_thread(list_mcp_servers)}


@app.post("/api/mcp/{server_id:path}/test")
async def api_mcp_test(server_id: str, _user: str = Depends(get_current_user)):
    try:
        return await test_mcp_server(server_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- Scheduled Tasks & Auto-Update ---

@app.get("/api/schedules")
async def api_schedules_get(_user: str = Depends(get_current_user)):
    return get_schedules()


@app.post("/api/schedules/auto-update")
async def api_schedules_auto_update(body: AutoUpdateBody, _user: str = Depends(get_current_user)):
    return {"auto_update_clis": set_auto_update(body.enabled, body.hour, body.minute)}


@app.post("/api/schedules/auto-backup")
def api_schedules_auto_backup(body: AutoBackupBody, _user: str = Depends(health._only_owner)):
    return {"auto_backup": set_auto_backup(body.enabled, body.hour, body.minute)}


@app.post("/api/schedules/tasks")
async def api_schedules_upsert(body: ScheduledTaskBody, _user: str = Depends(get_current_user)):
    try:
        task = upsert_scheduled_task(**body.model_dump(exclude={"id"}), task_id=body.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"task": task}


@app.post("/api/schedules/tasks/{task_id}/enabled")
async def api_schedules_enabled(task_id: str, body: EnabledBody, _user: str = Depends(get_current_user)):
    try:
        return {"task": set_scheduled_enabled(task_id, body.enabled)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/schedules/tasks/{task_id}")
async def api_schedules_delete(task_id: str, _user: str = Depends(get_current_user)):
    return {"ok": delete_scheduled_task(task_id)}


@app.post("/api/schedules/tasks/{task_id}/run")
async def api_schedules_run(task_id: str, _user: str = Depends(get_current_user)):
    try:
        return await run_task_now(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- Chat Export (Markdown) ---

@app.get("/api/chats/{chat_id}/export")
async def api_chat_export(chat_id: str, _user: str = Depends(get_current_user)):
    try:
        fname, md = export_chat_markdown(chat_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        # Navnet med æ, ø og å står for sig, for ellers læser Safari dem forkert.
        headers={"Content-Disposition": f"attachment; filename=\"{fname.encode('ascii', 'replace').decode().replace('?', '_')}\"; filename*=UTF-8''{quote(fname)}"},
    )


# --- File Browser & Code Viewer ---

@app.get("/api/files/list")
async def api_files_list(cwd: str, subpath: str = "", _user: str = Depends(get_current_user)):
    try:
        return await asyncio.to_thread(list_directory_entries, cwd, subpath)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/files/read")
async def api_files_read(cwd: str, path: str, _user: str = Depends(get_current_user)):
    try:
        return await asyncio.to_thread(read_project_file, cwd, path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- Local PC Control Companion (macOS & Windows Desktop App) ---

@app.websocket("/ws/companion")
async def ws_companion(websocket: WebSocket):
    user = await asyncio.to_thread(get_ws_user, websocket)
    if not user:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    client = None
    try:
        hello_raw = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
        hello = json.loads(hello_raw)
        session = websocket.cookies.get(SESSION_COOKIE)
        client = register_companion(websocket, hello, session if validate_token(session) else None)
        await websocket.send_text(json.dumps({"type": "registered", "id": client.id}))
        while True:
            if (msg := await receive_companion_message(websocket)) is not None:
                handle_companion_message(client.id, msg)
    except Exception:
        pass
    finally:
        if client:
            unregister_companion(client.id)


app.include_router(styring.router)
app.include_router(usb_link.router)
app.include_router(machines_api.router)
app.include_router(rooms_api.router)
app.include_router(media.router)
app.include_router(advisor.router)
app.include_router(gallery.router)
app.include_router(changes.router)
app.include_router(browser_link.router)
app.include_router(backup.router)


# --- WebSocket PTY Terminal ---

def _set_winsize(fd: int, rows: int, cols: int) -> None:
    rows = max(5, min(200, rows))
    cols = max(20, min(400, cols))
    winsize = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def _reap(pid: int) -> None:
    """Lukker programmet bag en terminal og samler det op, så der ikke bliver en død proces tilbage. Selve tmux kører videre."""
    try:
        for sig in (signal.SIGHUP, signal.SIGKILL):
            os.kill(pid, sig)
            for _ in range(40):
                if os.waitpid(pid, os.WNOHANG)[0]:
                    return
                time.sleep(0.05)
    except (ProcessLookupError, ChildProcessError):
        pass


@app.websocket("/ws/terminal/{sid}")
async def ws_terminal(websocket: WebSocket, sid: str):
    with open_line(websocket) as gone:
        user = await asyncio.to_thread(get_ws_user, websocket)
        who = await asyncio.to_thread(auth.client_ip, websocket)
        if not user:
            # Fremmede kan gentage det i det uendelige, så det skrives højst én gang i minuttet.
            await asyncio.to_thread(security_log.record, "terminal_open", ip=who, ok=False, every=60)
            await websocket.close(code=4401)
            return
        if not await asyncio.to_thread(session_exists, sid):
            await websocket.close(code=4404)
            return
        await websocket.accept()
        await asyncio.to_thread(security_log.record, "terminal_open", actor=user, ip=who, ok=True, detail={"sid": sid})
        await _terminal(websocket, sid, gone)


async def _terminal(websocket: WebSocket, sid: str, gone: asyncio.Event) -> None:
    tmux_name = f"{PREFIX}{sid}"
    master_fd, slave_fd = pty.openpty()
    _set_winsize(master_fd, 32, 120)

    env = os.environ.copy()
    env["TERM"] = "xterm-256color"

    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
            os.dup2(slave_fd, 0)
            os.dup2(slave_fd, 1)
            os.dup2(slave_fd, 2)
            os.close(master_fd)
            os.close(slave_fd)
            os.execvpe("tmux", ["tmux", "attach-session", "-t", f"={tmux_name}"], env)
        except Exception:
            os._exit(1)

    os.close(slave_fd)
    flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
    fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes] = asyncio.Queue()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    full = 64  # stykker på højst 8 KB. Kan siden ikke følge med, venter terminalen, i stedet for at det hober sig op her

    def _on_pty_read() -> None:
        try:
            data = os.read(master_fd, 8192)
        except BlockingIOError:
            return
        except OSError:  # programmet er slut
            data = b""
        queue.put_nowait(data)
        if not data or queue.qsize() >= full:
            loop.remove_reader(master_fd)

    loop.add_reader(master_fd, _on_pty_read)

    async def _send_loop() -> None:
        while chunk := await queue.get():
            if queue.qsize() == full - 1:  # der var fyldt, og nu er der plads igen
                loop.add_reader(master_fd, _on_pty_read)
            await websocket.send_text(decoder.decode(chunk))

    async def _receive_loop() -> None:
        while True:
            msg = await websocket.receive_text()
            if msg.startswith("\x00RESIZE:"):
                try:
                    parts = msg[8:].split(",")
                    cols, rows = int(parts[0]), int(parts[1])
                    _set_winsize(master_fd, rows, cols)
                except Exception:
                    pass
            else:
                data = msg.encode("utf-8")
                stuck = loop.time() + 30  # et program, der slet ikke læser, må ikke holde forbindelsen for evigt
                while data and loop.time() < stuck:  # terminalen tager kun en del ad gangen, når der indsættes meget tekst
                    try:
                        data = data[os.write(master_fd, data):]
                        stuck = loop.time() + 30
                    except BlockingIOError:
                        await asyncio.sleep(0.01)

    tasks = [asyncio.create_task(job()) for job in (_send_loop, _receive_loop, gone.wait)]
    try:
        # Er programmet slut, siden lukket eller loginnet logget ud, er det hele forbi.
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        loop.remove_reader(master_fd)
        for task in tasks:
            task.cancel()
        os.close(master_fd)
        loop.run_in_executor(None, _reap, pid)
        await asyncio.gather(*tasks, return_exceptions=True)
    try:
        await websocket.close(code=4401 if gone.is_set() else 1000)
    except (RuntimeError, WebSocketDisconnect):
        pass  # siden er allerede lukket
