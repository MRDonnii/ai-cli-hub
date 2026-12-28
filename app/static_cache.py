"""Indholdsbaseret versionsmærke, bundt-cache og Cache-Control for statiske filer."""
from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path

STATIC_DIR = Path(__file__).parent / "static"

# Rækkefølgen er vigtig: poller.js først, og senere stilark går forud for tidligere.
BUNDLE_CSS = (
    "vendor/xterm.css",
    "app.css",
    "chat.css",
    "usage.css",
    "v3.css",
    "v31.css",
    "v4.css",
    "machines.css",
    "media.css",
    "ui.css",
    "guests.css",
    "shell.css",
    "theme.css",
    "story.css",
    "viewer.css",
    "changes.css",
    "pages.css",
    "mobile.css",
    "kind.css",
    "extras.css",
    "actions.css",
    "raad.css",
    "voice.css",
    "dikt.css",
    "husk.css",
    "forbrug.css",
    "modeller.css",
    "since.css",
    "agenter.css",
    "spoerg.css",
    "advisor.css",
    "kortned.css",
    "styring.css",
    "welcome.css",
    "find.css",
    "nyt.css",
    "importer.css",
    "assistent.css",
)
BUNDLE_JS = (
    "poller.js",
    "ui.js",
    "app.js",
    "story.js",
    "highlight.js",
    "code.js",
    "chat.js",
    "usage.js",
    "history.js",
    "v3.js",
    "v31.js",
    "v4.js",
    "machines.js",
    "rooms.js",
    "tailscale.js",
    "ollama.js",
    "settings.js",
    "media.js",
    "guests.js",
    "spoerg.js",
    "kind.js",
    "shell.js",
    "find.js",
    "arkiv.js",
    "viewer.js",
    "changes.js",
    "pages.js",
    "mobile.js",
    "extras.js",
    "actions.js",
    "raad.js",
    "voice.js",
    "husk.js",
    "modeller.js",
    "forbrug.js",
    "dikt.js",
    "since.js",
    "agenter.js",
    "assistent.js",
    "advisor.js",
    "kortned.js",
    "styring.js",
    "theme.js",
    "welcome.js",
    "browser.js",
    "backup.js",
    "nyt.js",
    "importer.js",
)

_STATIC_URL_RE = re.compile(r'(/static/[^"\'\s?)]+)(?:\?v=[^"\'\s)]+)?')
_CSS_TAG_RE = re.compile(r'<link rel="stylesheet" href="/static/bundle\.css[^"]*"\s*/?>')
_JS_TAG_RE = re.compile(r'<script src="/static/bundle\.js[^"]*" defer></script>')

_lock = threading.Lock()
_version_cache: dict[str, tuple[tuple[tuple[str, int, int], ...], str]] = {}
_bundle_cache: dict[tuple[str, str, str], tuple[tuple[tuple[str, int, int], ...], str]] = {}


def _scan_static(static_dir: Path) -> list[tuple[str, Path, int, int]]:
    """Returnerer sorterede (rel_path, full_path, mtime_ns, size) for alle filer under static_dir."""
    entries: list[tuple[str, Path, int, int]] = []
    seen_dirs: set[tuple[int, int]] = set()
    for root, dirs, files in os.walk(static_dir, followlinks=True):
        try:
            dir_st = os.stat(root)
        except OSError:
            dirs[:] = []
            continue
        dir_id = (dir_st.st_dev, dir_st.st_ino)
        if dir_id in seen_dirs:
            dirs[:] = []
            continue
        seen_dirs.add(dir_id)
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for fname in sorted(files):
            full = Path(root) / fname
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, static_dir).replace(os.sep, "/")
            entries.append((rel, full, st.st_mtime_ns, st.st_size))
    entries.sort(key=lambda item: item[0])
    return entries


def static_version(static_dir: Path = STATIC_DIR) -> str:
    """Indholdsbaseret hash udregnet fra de faktiske statiske filer. Opdateres straks ved filændring."""
    key = str(static_dir.resolve())
    entries = _scan_static(static_dir)
    fp = tuple((rel, mtime_ns, size) for rel, _full, mtime_ns, size in entries)
    with _lock:
        cached = _version_cache.get(key)
        if cached and cached[0] == fp:
            return cached[1]

    digest = hashlib.sha256()
    digest.update((",".join(BUNDLE_CSS) + "\0" + ",".join(BUNDLE_JS) + "\0").encode("utf-8"))
    for rel, full, _mtime_ns, _size in entries:
        try:
            data = full.read_bytes()
        except OSError:
            continue
        digest.update(rel.encode("utf-8") + b"\0" + data + b"\0")
    version = digest.hexdigest()[:12]

    with _lock:
        _version_cache[key] = (fp, version)
    return version


def stamp_static(text: str, static_dir: Path = STATIC_DIR) -> str:
    """Sætter aktuelt ?v=<hash> på alle /static/-henvisninger (undtagen en.json)."""
    version = static_version(static_dir)

    def _repl(match: re.Match[str]) -> str:
        path = match.group(1)
        if path == "/static/en.json":
            return path
        return f"{path}?v={version}"

    return _STATIC_URL_RE.sub(_repl, text)


def bundling() -> bool:
    """AI_HUB_BUNDLE=0 slår samlingen fra, så siden henter filerne enkeltvis (til fejlsøgning og som nødudgang)."""
    return os.environ.get("AI_HUB_BUNDLE", "1") != "0"


def unbundle(html: str) -> str:
    """Skifter de to samlede filer i forsiden ud med de enkelte filer i samme rækkefølge."""
    css = "\n  ".join(f'<link rel="stylesheet" href="/static/{name}" />' for name in BUNDLE_CSS)
    js = "\n  ".join(f'<script src="/static/single/{name}" defer></script>' for name in BUNDLE_JS)
    return _JS_TAG_RE.sub(lambda _m: js, _CSS_TAG_RE.sub(lambda _m: css, html))


def single_js(name: str, static_dir: Path = STATIC_DIR, home: str = "") -> str | None:
    """Én af de samlede JS-filer for sig, med samme hjemmemappe som i bundtet."""
    if name not in BUNDLE_JS or not (static_dir / name).is_file():
        return None
    return _with_home((static_dir / name).read_text(encoding="utf-8"), home)


def _with_home(text: str, home: str) -> str:
    """Filerne er skrevet med standardmappen. Har hubben en anden hjemmemappe, bruges den."""
    return text.replace("/home/aihub", home) if home and home != "/home/aihub" else text


def _bundle_fp(static_dir: Path, names: tuple[str, ...]) -> tuple[tuple[str, int, int], ...]:
    fp: list[tuple[str, int, int]] = []
    for name in names:
        try:
            st = os.stat(static_dir / name)
            fp.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            fp.append((name, -1, -1))
    return tuple(fp)


def bundle_css(static_dir: Path = STATIC_DIR) -> str:
    """Samler og cacher bundle.css i hukommelsen; genopbygges hvis en kildefil ændres."""
    cache_key = ("css", str(static_dir.resolve()), "")
    fp = _bundle_fp(static_dir, BUNDLE_CSS)
    with _lock:
        cached = _bundle_cache.get(cache_key)
        if cached and cached[0] == fp:
            return cached[1]

    parts = []
    for name in BUNDLE_CSS:
        f = static_dir / name
        if f.is_file():
            parts.append(f"/* === {name} === */\n" + f.read_text(encoding="utf-8"))
    content = "\n".join(parts)

    with _lock:
        _bundle_cache[cache_key] = (fp, content)
    return content


def bundle_js(static_dir: Path = STATIC_DIR, home: str = "") -> str:
    """Samler og cacher bundle.js i hukommelsen; genopbygges hvis en kildefil ændres."""
    cache_key = ("js", str(static_dir.resolve()), home)
    fp = _bundle_fp(static_dir, BUNDLE_JS)
    with _lock:
        cached = _bundle_cache.get(cache_key)
        if cached and cached[0] == fp:
            return cached[1]

    parts = []
    for name in BUNDLE_JS:
        f = static_dir / name
        if f.is_file():
            # Hver fil for sig i try: fejler én under opstart, kører de næste stadig, som da de var enkelte filer.
            # Det kræver, at ingen af filerne erklærer noget yderst (det holder en prøve øje med).
            parts.append(f"\n;/* === {name} === */\ntry {{\n" + f.read_text(encoding="utf-8")
                         + "\n} catch (err) { reportError(err); }")
    content = _with_home("\n".join(parts), home)

    with _lock:
        _bundle_cache[cache_key] = (fp, content)
    return content


def cache_control(
    path: str,
    query_v: str | None,
    status_code: int = 200,
    static_dir: Path = STATIC_DIR,
) -> str | None:
    """Returnerer Cache-Control-header for forsiden og /static/-stier."""
    if path == "/":
        return "no-cache, no-store, must-revalidate"
    if path.startswith("/static/"):
        if path == "/static/en.json":
            return "no-cache"
        if status_code in (200, 304) and query_v and query_v == static_version(static_dir):
            return "public, max-age=31536000, immutable"
        return "no-cache, no-store, must-revalidate"
    return None
