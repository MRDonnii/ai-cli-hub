"""De hjælpere, en Claude selv har sat i gang. Claude melder, når de begynder og slutter, også når de arbejder videre i baggrunden."""
from __future__ import annotations

import time
from typing import Any

from app import flow

ENDED = ("completed", "failed", "killed", "stopped", "cancelled")


class Helpers:
    def __init__(self) -> None:
        self.at: dict[str, dict[str, Any]] = {}  # nøglen er det trin, der satte hjælperen i gang
        self.behind: set[str] = set()  # dem, Claude har meldt i baggrunden. Det siges, før de begynder

    def list(self) -> list[dict[str, Any]]:
        return list(self.at.values())

    def see(self, ev: dict[str, Any]) -> None:
        kind = ev.get("type")
        if kind in ("assistant", "user"):
            message = ev.get("message") or {}
            content = message.get("content")
            parent = str(ev.get("parent_tool_use_id") or "")
            mine = self.at.get(parent)
            if mine and kind == "assistant" and message.get("model"):
                mine["model"] = message["model"]
            for blk in content if isinstance(content, list) else ():
                if not isinstance(blk, dict):
                    continue
                if blk.get("type") == "tool_use":
                    self._begin(blk, mine, parent)
                elif blk.get("type") == "tool_result":
                    self._end(blk, mine)
        elif kind == "system":
            self._system(ev)
        elif kind == "result":  # svaret er slut. Kun dem i baggrunden kan stadig være i gang
            self._keep(self._stays)

    def _begin(self, blk: dict[str, Any], mine: dict[str, Any] | None, parent: str) -> None:
        name, given = str(blk.get("name") or ""), blk.get("input")
        step = flow.step(name, given)
        if mine:
            mine.update(step={"kind": step["kind"], "label": flow.words(step)}, at=time.time())
        key = str(blk.get("id") or "")
        if step["kind"] == "agent" and key:
            model = str(given.get("model") or "") if isinstance(given, dict) else ""
            self.at.setdefault(key, self._new(flow.words(step))).update(model=model, parent=parent if mine else "")

    def _end(self, blk: dict[str, Any], mine: dict[str, Any] | None) -> None:
        if mine:
            mine.update(step=None, at=time.time())
        key = str(blk.get("tool_use_id") or "")
        if key in self.at and not self.at[key]["bg"]:  # i baggrunden betyder svaret kun, at den er sat i gang
            self._keep(lambda h, gone=self.at[key]: h is not gone)

    def _system(self, ev: dict[str, Any]) -> None:
        sub, task = ev.get("subtype"), str(ev.get("task_id") or "")
        if sub == "task_started" and any(w in str(ev.get("task_type")) for w in ("agent", "workflow")):
            key = str(ev.get("tool_use_id") or task)
            h = self.at.setdefault(key, self._new(str(ev.get("description") or "")[:flow.LABEL]))
            flow_run = "workflow" in str(ev.get("task_type"))  # et hold arbejder altid videre i baggrunden
            h.update(task=task, bg=bool(ev.get("is_backgrounded")) or flow_run or task in self.behind)
            h["name"] = h["name"] or str(ev.get("workflow_name") or "")
        elif sub == "task_progress":
            now = time.time()
            for h in self.list():
                if h["task"] == task:
                    h["at"] = now
                    h["about"] = str(ev.get("summary") or h["about"])[:flow.LABEL]
                    if isinstance(ev.get("workflow_progress"), list):
                        self._crew(h, ev["workflow_progress"])
        elif sub == "task_updated":
            patch = ev.get("patch") or {}
            if patch.get("status") in ENDED:
                self._keep(lambda h: h["task"] != task)
            elif patch.get("is_backgrounded"):
                for h in self.list():
                    h["bg"] = h["bg"] or h["task"] == task
        elif sub == "task_notification" and ev.get("status") in ENDED:
            self._keep(lambda h: h["task"] != task)
        elif sub == "background_tasks_changed" and isinstance(ev.get("tasks"), list):
            left = {str(t.get("task_id")) for t in ev["tasks"] if isinstance(t, dict)}
            self.behind = left
            self._keep(lambda h: not h["bg"] or h["task"] in left)

    @staticmethod
    def _new(name: str) -> dict[str, Any]:
        return {"name": name, "model": "", "task": "", "bg": False, "step": None, "at": time.time(), "about": "", "since": time.time(), "parent": "", "crew": {}}

    @staticmethod
    def _crew(h: dict[str, Any], told: list[Any]) -> None:
        """Agenterne på et hold. De melder ikke selv noget, men holdet fortæller, hvem der er i gang, og med hvad."""
        for a in told:
            if not isinstance(a, dict) or a.get("type") != "workflow_agent":
                continue
            start, tool = a.get("startedAt"), str(a.get("lastToolName") or "")
            if not isinstance(start, (int, float)) or a.get("state") not in ("start", "progress"):
                h["crew"].pop(a.get("index"), None)
                continue
            label = str(a.get("lastToolSummary") or "")[:flow.LABEL]
            last = a.get("lastProgressAt")
            h["crew"][a.get("index")] = {"at": (last if isinstance(last, (int, float)) else start) / 1000, "about": str(a.get("phaseTitle") or "")[:60], "name": str(a.get("label") or "")[:flow.LABEL], "model": str(a.get("model") or ""), "since": start / 1000,
                                         "step": {"kind": flow.kind_of(tool), "label": label or flow.words(flow.step(tool))} if tool else None}

    def _stays(self, h: dict[str, Any]) -> bool:
        """I baggrunden, eller sat i gang af en, der er."""
        seen: set[int] = set()
        while not h["bg"] and h["parent"] in self.at:
            if id(h) in seen:
                return False
            seen.add(id(h))
            h = self.at[h["parent"]]
        return h["bg"]

    def _keep(self, wanted: Any) -> None:
        self.at = {k: h for k, h in self.at.items() if wanted(h)}
        # Slutter en hjælper, slutter også dem, den selv ventede på
        while gone := [k for k, h in self.at.items() if h["parent"] and h["parent"] not in self.at and not h["bg"]]:
            for k in gone:
                self.at.pop(k)
