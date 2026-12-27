from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app import filer, sprog

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
SKILLS_FILE = DATA_DIR / "skills.json"
_LOCK = threading.RLock()
_depth = 0  # kun rørt, mens _LOCK holdes


@contextmanager
def _sync_lock() -> Iterator[None]:
    """Én ad gangen, både mellem tråde og mellem to hubber under en opdatering. Må gerne tages igen i samme tråd."""
    global _depth
    with _LOCK:
        # flock på en ny filbeskrivelse venter på den, vi selv holder, så den tages kun yderst.
        if _depth:
            yield
            return
        SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(SKILLS_FILE.with_name("skills-sync.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            _depth = 1
            try:
                yield
            finally:
                _depth = 0


DEFAULT_SKILLS: list[dict[str, Any]] = [
    {
        "id": "plan",
        "slug": "plan",
        "name": "Planlæg først",
        "description": "Lav en kort, konkret trin-for-trin plan før der ændres kode eller filer.",
        "prompt": (
            "Før du ændrer nogen filer eller kører kommandoer der ændrer tilstand: "
            "analyser opgaven kort, list en konkret trin-for-trin plan (3-7 punkter) med "
            "risici/faldgruber, og afvent brugerens OK før udførelse."
        ),
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "review",
        "slug": "review",
        "name": "Code Review",
        "description": "Grundig gennemgang for fejl, sikkerhedshuller, performance og edge cases.",
        "prompt": (
            "Lav et skarpt code review af de relevante ændringer/filer. Prioritér efter: "
            "1) kritiske fejl/sikkerhed, 2) logiske fejl/edge cases, 3) performance/vedligeholdelse. "
            "Vær konkret med filnavn, linjenummer og foreslået rettelse."
        ),
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "debug",
        "slug": "debug",
        "name": "Systematisk fejlfinding",
        "description": "Find den præcise rodårsag via logs og test før rettelse.",
        "prompt": (
            "Find den eksakte rodårsag først via målrettede log-/status-tjek (dump ikke store logs). "
            "Forklar kort årsagen, ret den rent ved kilden, og verificér at fejlen er væk."
        ),
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "kort",
        "slug": "kort",
        "name": "Kort & kontant",
        "description": "Svar ultrakort på dansk i punkter uden fyld.",
        "prompt": "Svar kort, præcist og på dansk i punktopstilling uden unødvendig forklaring.",
        "enabled": True,
        "builtin": True,
    },
]


def _spoken(s: dict[str, Any]) -> dict[str, Any]:
    """Den indbyggede "kort" beder om svar på dansk. Den følger sproget, til brugeren selv retter den."""
    return {**s, "prompt": s["prompt"].replace("på dansk", "på engelsk")} if s["id"] == "kort" and sprog.english() else s


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", text.strip().lower()).strip("-")
    return s[:40] or "skill"


def _defaults() -> list[dict[str, Any]]:
    now = int(time.time())
    return [{**s, "updated_at": now} for s in DEFAULT_SKILLS]


def _load_skills() -> list[dict[str, Any]]:
    """Rejser filer.FilFejl, hvis filen er der, men ikke kan læses. Ellers ville brugerens egne skills blive slettet, også hos agenterne."""
    if not SKILLS_FILE.exists():
        with _sync_lock():
            with filer.edit(SKILLS_FILE, []) as items:
                items.extend([] if items else _defaults())
            sync_skills_to_clis(items)
            return items
    return filer.read(SKILLS_FILE, [])


def _yaml_description(text: str) -> str:
    raw = str(text or "").replace("\r", "")
    lines = [ln for ln in raw.splitlines() if ln.strip() != "---"]
    cleaned = " ".join(ln.strip() for ln in lines if ln.strip()).strip()
    return json.dumps(cleaned, ensure_ascii=False)


def sync_skills_to_clis(items: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """Synkroniserer aktiverede AI CLI Hub-skills til Claude, Codex og Antigravity som SKILL.md."""
    with _sync_lock():
        skills = items if items is not None else _load_skills()
        targets = [
            HOME / ".claude" / "skills",
            HOME / ".codex" / "skills",
            HOME / ".gemini" / "config" / "skills",
        ]
        # Konti, der er tilføjet, peger på de samme mapper (se accounts.prepare).
        counts: dict[str, int] = {}
        for base in targets:
            try:
                base.mkdir(parents=True, exist_ok=True)
                # Fjern gamle aihub-* skill-mapper der ikke længere findes/er aktive
                active_dirs = {f"aihub-{s['slug']}" for s in skills if s.get("enabled", True)}
                for child in base.iterdir():
                    if child.name.startswith("aihub-") and child.name not in active_dirs:
                        if child.is_symlink():
                            child.unlink(missing_ok=True)
                        elif child.is_dir():
                            shutil.rmtree(child)
                written = 0
                for s in skills:
                    if not s.get("enabled", True):
                        continue
                    sdir = base / f"aihub-{s['slug']}"
                    sdir.mkdir(parents=True, exist_ok=True)
                    safe_name = str(s["name"]).replace("\r", "").replace("\n", " ").strip()
                    content = (
                        f"---\n"
                        f"name: {s['slug']}\n"
                        f"description: {_yaml_description(s.get('description', ''))}\n"
                        f"---\n\n"
                        f"# {safe_name}\n\n"
                        f"{_spoken(s)['prompt']}\n"
                    )
                    (sdir / "SKILL.md").write_text(content, encoding="utf-8")
                    written += 1
                counts[str(base)] = written
            except Exception:
                counts[str(base)] = 0
        return counts


def list_skills() -> list[dict[str, Any]]:
    return _load_skills()


def upsert_skill(
    name: str,
    prompt: str,
    description: str = "",
    slug: str | None = None,
    skill_id: str | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    clean_slug = _slugify(slug or name)
    now = int(time.time())

    with _sync_lock():
        with filer.edit(SKILLS_FILE, _defaults()) as skills:
            item = next((s for s in skills if skill_id and s["id"] == skill_id), None)
            # En skill kan have fået et nyt navn, men beholder sit gamle id, så begge dele skal være ledige
            taken = {s["slug"] for s in skills if s is not item} | (set() if item else {s["id"] for s in skills})
            final_slug, idx = clean_slug, 2
            while final_slug in taken:
                final_slug, idx = f"{clean_slug}-{idx}", idx + 1
            if item:
                item["name"] = name.strip() or item["name"]
                item["slug"] = final_slug
                item["description"] = description.strip()
                item["prompt"] = prompt.strip()
                item["enabled"] = bool(enabled)
                item["updated_at"] = now
            else:
                item = {
                    "id": final_slug,
                    "slug": final_slug,
                    "name": name.strip() or final_slug,
                    "description": description.strip(),
                    "prompt": prompt.strip(),
                    "enabled": bool(enabled),
                    "builtin": False,
                    "updated_at": now,
                }
                skills.append(item)
        sync_skills_to_clis(skills)
        return item


def delete_skill(skill_id: str) -> bool:
    with _sync_lock():
        with filer.edit(SKILLS_FILE, _defaults()) as skills:
            left = [s for s in skills if s["id"] != skill_id]
            if len(left) == len(skills):
                return False
            skills[:] = left
        sync_skills_to_clis(skills)
        return True


def resolve_skills_for_prompt(prompt: str, selected_ids: list[str] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Finder både eksplicit valgte skills og /slug-kommandoer i starten af prompten."""
    try:
        skills = _load_skills()
    except filer.FilFejl:
        if selected_ids:  # den, der er valgt, må ikke bare mangle
            raise
        skills = []
    by_id = {s["id"]: s for s in skills if s.get("enabled", True)}
    by_slug = {s["slug"].lower(): s for s in skills if s.get("enabled", True)}

    applied: list[dict[str, Any]] = []
    seen: set[str] = set()

    for sid in selected_ids or []:
        s = by_id.get(sid)
        if s and s["id"] not in seen:
            applied.append(_spoken(s))
            seen.add(s["id"])

    # Udtræk evt. /slug i starten af beskeden (f.eks. "/review tjek main.py")
    cleaned_prompt = prompt.strip()
    while cleaned_prompt.startswith("/"):
        m = re.match(r"^/([a-zA-Z0-9_-]+)(?:\s+(.*))?$", cleaned_prompt, re.DOTALL)
        if not m:
            break
        token = m.group(1).lower()
        if token in by_slug:
            s = by_slug[token]
            if s["id"] not in seen:
                applied.append(_spoken(s))
                seen.add(s["id"])
            cleaned_prompt = (m.group(2) or "").strip()
        else:
            break

    return cleaned_prompt or prompt.strip(), applied
