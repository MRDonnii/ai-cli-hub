"""Siden sidst: det, agenterne er blevet færdige med, mens brugeren var væk. Regnes ud af samtalerne, uden at spørge en AI."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import branch, changes, push, watch
from app.auth import get_current_user
from app.chat_manager import is_running, list_chats, load_chat

ORDER = {"asks": 0, "failed": 1, "done": 2}
router = APIRouter()


def _files(messages: list[dict[str, Any]]) -> int:
    paths: set[str] = set()
    for m in messages:
        known = (m.get("changed") or {}).get("files")
        paths.update([f["p"] for f in known] if known is not None else changes.old_paths(m))
    return len(paths)


def _row(meta: dict[str, Any], new: dict[str, Any]) -> dict[str, Any] | None:
    chat = load_chat(meta["id"])
    answers = [m for m in branch.visible(chat or {"messages": []}) if m.get("role") == "assistant"]
    if not answers:
        return None
    # Svar efter det, der blev givet besked om, er planlagte opgaver uden noget at melde. De må ikke skygge for det.
    answers = [m for m in answers if not new["last"] or (m.get("created_at") or 0) <= new["last"]] or answers
    since = [m for m in answers if new["at"] and (m.get("created_at") or 0) >= new["at"]] or answers[-1:]
    last = since[-1]
    state = "failed" if new["failed"] else "asks" if new["asks"] or meta.get("question") else "done"
    line = push.first_line(str(last.get("content") or "").replace("⚠️", ""), 160)
    if last.get("interrupted"):
        line = "Svaret blev afbrudt, før det var færdigt."
    elif state == "asks":
        line = meta.get("question") or line
    return {
        "id": meta["id"], "title": meta["title"], "provider": last.get("provider") or meta["provider"], "state": state,
        "line": line, "files": _files(since), "at": last.get("created_at") or meta["updated_at"], "upto": new["last"],
    }


def rows() -> list[dict[str, Any]]:
    """En række pr. samtale. Dem, der venter på svar eller gik galt, står øverst."""
    news = push.news()
    found = [_row(c, news[c["id"]]) for c in list_chats() if c["id"] in news and not is_running(c["id"])]
    return sorted((r for r in found if r), key=lambda r: (ORDER[r["state"]], -r["at"]))


class SeenBody(BaseModel):
    seen: dict[str, int] | None = None  # samtale: hvor langt listen på skærmen nåede (upto)


@router.get("/api/since")
def api_since(_user: str = Depends(get_current_user)):
    items = rows()
    alerts = watch.alerts()
    by_chat = {a["chat_id"]: a["actions"] for a in alerts if a["kind"] == "failed" and a.get("chat_id")}
    for r in items:
        if r["state"] == "failed" and r["id"] in by_chat:
            r["actions"] = by_chat[r["id"]]
    # Undgå dublet for fejlede samtaler, der allerede står i rows
    seen_failed = {r["id"] for r in items if r["state"] == "failed"}
    extra = [a for a in alerts if not (a["kind"] == "failed" and a.get("chat_id") in seen_failed)]
    return {"rows": items, "watch": extra}


@router.post("/api/since/seen")
def api_since_seen(body: SeenBody, _user: str = Depends(get_current_user)):
    if body.seen is None:  # sider fra før 4.18.1 siger ikke, hvor langt de nåede
        raise HTTPException(status_code=409, detail="Hubben er opdateret imens. Genindlæs siden, og prøv igen.")
    push.all_seen(body.seen)
    return {"left": list(push.news())}
