from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from app import handover
from app.chat_manager import create_chat, stream_chat_turn
from app.cli_manager import start_cli_update

DATA_DIR = Path(os.environ.get("AI_HUB_DATA_DIR", "/data"))
SCHED_FILE = DATA_DIR / "schedules.json"

_LOOP_TASK: asyncio.Task[Any] | None = None


def _default_data() -> dict[str, Any]:
    return {
        "auto_update_clis": {
            "enabled": True,
            "hour": 4,
            "minute": 0,
            "last_run_date": "",
            "last_status": "",
        },
        "tasks": [],
    }


def _load() -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SCHED_FILE.exists():
        try:
            data = json.loads(SCHED_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("auto_update_clis", _default_data()["auto_update_clis"])
                data.setdefault("tasks", [])
                return data
        except Exception:
            pass
    d = _default_data()
    _save(d)
    return d


def _save(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SCHED_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(SCHED_FILE)


def get_schedules() -> dict[str, Any]:
    return _load()


def set_auto_update(enabled: bool, hour: int = 4, minute: int = 0) -> dict[str, Any]:
    data = _load()
    data["auto_update_clis"]["enabled"] = bool(enabled)
    data["auto_update_clis"]["hour"] = max(0, min(23, int(hour)))
    data["auto_update_clis"]["minute"] = max(0, min(59, int(minute)))
    _save(data)
    return data["auto_update_clis"]


def upsert_task(
    name: str,
    prompt: str,
    provider: str = "claude-primary",
    model: str = "",
    cwd: str = f"{Path.home()}/projects",
    hour: int = 7,
    minute: int = 30,
    enabled: bool = True,
    task_id: str | None = None,
) -> dict[str, Any]:
    data = _load()
    if task_id:
        for t in data["tasks"]:
            if t["id"] == task_id:
                t.update({
                    "name": name.strip() or t["name"],
                    "prompt": prompt.strip(),
                    "provider": provider,
                    "model": model,
                    "cwd": cwd,
                    "hour": max(0, min(23, int(hour))),
                    "minute": max(0, min(59, int(minute))),
                    "enabled": bool(enabled),
                })
                _save(data)
                return t
    item = {
        "id": secrets.token_hex(4),
        "name": name.strip() or "Planlagt opgave",
        "prompt": prompt.strip(),
        "provider": provider,
        "model": model,
        "cwd": cwd,
        "hour": max(0, min(23, int(hour))),
        "minute": max(0, min(59, int(minute))),
        "enabled": bool(enabled),
        "last_run_date": "",
        "last_run_at": None,
        "last_chat_id": None,
        "last_status": "Ikke kørt endnu",
    }
    data["tasks"].append(item)
    _save(data)
    return item


def delete_task(task_id: str) -> bool:
    data = _load()
    before = len(data["tasks"])
    data["tasks"] = [t for t in data["tasks"] if t["id"] != task_id]
    if len(data["tasks"]) == before:
        return False
    _save(data)
    return True


async def run_task_now(task_id: str) -> dict[str, Any]:
    data = _load()
    task = next((t for t in data["tasks"] if t["id"] == task_id), None)
    if not task:
        raise ValueError("Opgave ikke fundet")

    chat = create_chat(
        title=f"🕒 {task['name']}",
        cwd=task.get("cwd"),
        provider=task.get("provider", "claude-primary"),
        model=task.get("model", ""),
    )

    async def _exec() -> None:
        try:
            async for _ in stream_chat_turn(
                chat_id=chat["id"],
                raw_prompt=task["prompt"],
                provider=task.get("provider"),
                model=task.get("model") or None,
                cwd=task.get("cwd"),
            ):
                pass
            st = "OK"
        except Exception as exc:
            st = f"Fejl: {exc}"
        d2 = _load()
        for t in d2["tasks"]:
            if t["id"] == task_id:
                t["last_run_at"] = int(time.time())
                t["last_run_date"] = datetime.now().strftime("%Y-%m-%d")
                t["last_chat_id"] = chat["id"]
                t["last_status"] = st
        _save(d2)

    asyncio.create_task(_exec())
    return {"started": True, "chat_id": chat["id"]}


async def _scheduler_loop() -> None:
    while True:
        if not handover.is_active():
            await asyncio.sleep(1)
            continue
        try:
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            data = _load()

            # 1. Automatisk natlig CLI-opdatering
            au = data["auto_update_clis"]
            if au.get("enabled") and au.get("last_run_date") != today:
                if now.hour == int(au.get("hour", 4)) and now.minute >= int(au.get("minute", 0)):
                    au["last_run_date"] = today
                    au["last_status"] = f"Startet {now.strftime('%H:%M')}"
                    _save(data)
                    for cid in ("claude", "codex", "agy"):
                        try:
                            await start_cli_update(cid)
                        except Exception:
                            pass

            # 2. Brugerens planlagte agent-opgaver
            for t in data["tasks"]:
                if not t.get("enabled") or t.get("last_run_date") == today:
                    continue
                if now.hour == int(t.get("hour", 7)) and now.minute >= int(t.get("minute", 30)):
                    t["last_run_date"] = today
                    t["last_status"] = "Kører..."
                    _save(data)
                    try:
                        await run_task_now(t["id"])
                    except Exception:
                        pass
        except Exception:
            pass
        await asyncio.sleep(30)


def start_scheduler() -> None:
    global _LOOP_TASK
    if _LOOP_TASK is None or _LOOP_TASK.done():
        _LOOP_TASK = asyncio.create_task(_scheduler_loop())
