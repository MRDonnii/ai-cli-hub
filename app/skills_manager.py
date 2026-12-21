from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("HOME", "/home/aihub"))
DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
SKILLS_FILE = DATA_DIR / "skills.json"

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
        "id": "ha",
        "slug": "ha",
        "name": "Home Assistant Ekspert",
        "description": "Følg alle HA-regler: læs PROJECTS.md, ingen genstart uden OK, tjek .js.gz.",
        "prompt": (
            "Læs først /home/aihub/PROJECTS.md og relevante projektregler. "
            "Genstart ALDRIG Home Assistant uden udtrykkelig tilladelse. "
            "Ved redigering af .js i /mnt/ha-config/www/ skal eventuel .js.gz altid genkomprimeres og verificeres. "
            "Hold personlige data ude af offentlige repos."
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


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", text.strip().lower()).strip("-")
    return s[:40] or "skill"


def _load_skills() -> list[dict[str, Any]]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SKILLS_FILE.exists():
        try:
            data = json.loads(SKILLS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    now = int(time.time())
    items = [{**s, "updated_at": now} for s in DEFAULT_SKILLS]
    _save_skills(items)
    sync_skills_to_clis(items)
    return items


def _save_skills(items: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SKILLS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(SKILLS_FILE)


def sync_skills_to_clis(items: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """Synkroniserer aktiverede AI CLI Hub-skills til Claude, Codex og Antigravity som SKILL.md."""
    skills = items if items is not None else _load_skills()
    targets = [
        HOME / ".claude" / "skills",
        HOME / ".codex" / "skills",
        HOME / ".gemini" / "config" / "skills",
    ]
    counts: dict[str, int] = {}
    for base in targets:
        try:
            base.mkdir(parents=True, exist_ok=True)
            # Fjern gamle aihub-* skill-mapper der ikke længere findes/er aktive
            active_dirs = {f"aihub-{s['slug']}" for s in skills if s.get("enabled", True)}
            for child in base.iterdir():
                if child.is_dir() and child.name.startswith("aihub-") and child.name not in active_dirs:
                    for sub in child.rglob("*"):
                        if sub.is_file():
                            sub.unlink(missing_ok=True)
                    child.rmdir()
            written = 0
            for s in skills:
                if not s.get("enabled", True):
                    continue
                sdir = base / f"aihub-{s['slug']}"
                sdir.mkdir(parents=True, exist_ok=True)
                content = (
                    f"---\n"
                    f"name: {s['slug']}\n"
                    f"description: {s.get('description', '').replace(chr(10), ' ')}\n"
                    f"---\n\n"
                    f"# {s['name']}\n\n"
                    f"{s['prompt']}\n"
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
    skills = _load_skills()
    clean_slug = _slugify(slug or name)
    now = int(time.time())

    if skill_id:
        for s in skills:
            if s["id"] == skill_id:
                s["name"] = name.strip() or s["name"]
                s["slug"] = clean_slug
                s["description"] = description.strip()
                s["prompt"] = prompt.strip()
                s["enabled"] = bool(enabled)
                s["updated_at"] = now
                _save_skills(skills)
                sync_skills_to_clis(skills)
                return s

    # Sørg for unikt slug/id
    existing_slugs = {s["slug"] for s in skills}
    final_slug = clean_slug
    idx = 2
    while final_slug in existing_slugs:
        final_slug = f"{clean_slug}-{idx}"
        idx += 1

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
    _save_skills(skills)
    sync_skills_to_clis(skills)
    return item


def delete_skill(skill_id: str) -> bool:
    skills = _load_skills()
    new_list = [s for s in skills if s["id"] != skill_id]
    if len(new_list) == len(skills):
        return False
    _save_skills(new_list)
    sync_skills_to_clis(new_list)
    return True


def resolve_skills_for_prompt(prompt: str, selected_ids: list[str] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Finder både eksplicit valgte skills og /slug-kommandoer i starten af prompten."""
    skills = _load_skills()
    by_id = {s["id"]: s for s in skills if s.get("enabled", True)}
    by_slug = {s["slug"].lower(): s for s in skills if s.get("enabled", True)}

    applied: list[dict[str, Any]] = []
    seen: set[str] = set()

    for sid in selected_ids or []:
        s = by_id.get(sid)
        if s and s["id"] not in seen:
            applied.append(s)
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
                applied.append(s)
                seen.add(s["id"])
            cleaned_prompt = (m.group(2) or "").strip()
        else:
            break

    return cleaned_prompt or prompt.strip(), applied
