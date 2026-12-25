"""Hvor meget af samtalen agenten har i hukommelsen lige nu. Tallene kommer fra agenten selv og gemmes sammen med svaret."""
from __future__ import annotations

from typing import Any

from app import changes

_READ = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


class ContextUse:
    def __init__(self) -> None:
        self.used = self.size = 0
        self.first = 0  # læst første gang, efter at samtalen begyndte eller blev kortet ned. Så meget fylder den altid
        self.shrunk = False  # agenten kortede selv samtalen ned undervejs
        self.spent: dict[str, int] = {}  # Geminis forbrug i netop dette svar
        self._model = ""

    def _count(self, read: int, wrote: int) -> None:
        # Hvert kald læser hele samtalen igen. Derfor er det sidste kald det rigtige tal, ikke summen af dem.
        if read:
            self.used, self.first = read + wrote, self.first or read

    def _claude(self, usage: Any) -> None:
        if isinstance(usage, dict):
            self._count(sum(int(usage.get(k) or 0) for k in _READ), int(usage.get("output_tokens") or 0))

    def _shorter(self) -> None:
        self.used = self.first = 0
        self.shrunk = True

    def claude(self, ev: dict[str, Any]) -> None:
        """En hændelse fra Claude, mens den svarer, eller en linje i dens samtalefil."""
        if ev.get("parent_tool_use_id") or ev.get("isSidechain"):
            return  # en hjælper har sin egen hukommelse
        kind = ev.get("type")
        if kind == "assistant":
            msg = ev.get("message") or {}
            self._claude(msg.get("usage"))
            if not str(msg.get("model") or "").startswith("<"):
                self._model = str(msg.get("model") or self._model)
        elif kind == "system" and ev.get("subtype") == "compact_boundary":
            self._shorter()
        elif kind == "stream_event" and (ev.get("event") or {}).get("type") == "message_delta":
            usage = ev["event"].get("usage") or {}
            if usage.get("input_tokens") is not None:  # ældre udgaver melder kun det skrevne her
                self._claude(usage)
        elif kind == "result":
            calls = (ev.get("usage") or {}).get("iterations")
            if isinstance(calls, list) and calls:
                self._claude(calls[-1])
            for name, m in (ev.get("modelUsage") or {}).items():
                if self._model and str(name).split("[")[0] == self._model.split("[")[0] and isinstance(m, dict):
                    self.size = int(m.get("contextWindow") or 0) or self.size

    def agy(self, ev: dict[str, Any]) -> None:
        """Gemini melder hvert kald for sig. Tallet til sidst er lagt sammen for hele samtalen og kan ikke bruges."""
        step = ev.get("step_update") or {}
        usage = step.get("usage") if ev.get("event") == "step_update" else None
        if not isinstance(usage, dict):
            return
        new, again, wrote = (int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_tokens", "output_tokens"))
        for key, n in (("input_tokens", new), ("cache_read_input_tokens", again), ("output_tokens", wrote)):
            self.spent[key] = self.spent.get(key, 0) + n
        if step.get("step_type") == "agent_response":
            self._count(new + again, wrote)

    def codex(self, provider: str, session: str) -> None:
        """Codex skriver kun hukommelsen i sin egen fil om samtalen."""
        for line in changes._tail(changes.codex_log(provider, session), b'"token_count"', b'"compacted"', size=400_000):
            self.codex_line(line)

    def codex_line(self, line: dict[str, Any]) -> None:
        if line.get("type") == "compacted":
            self._shorter()
        info = (line.get("payload") or {}).get("info")
        if isinstance(info, dict):
            last = info.get("last_token_usage") or {}
            total = int(last.get("total_tokens") or 0)
            read = int(last.get("input_tokens") or total)
            self._count(read, max(0, total - read))
            self.size = int(info.get("model_context_window") or 0) or self.size

    def on(self, usage: dict[str, Any]) -> dict[str, Any]:
        if not self.used:
            return usage
        return {**usage, "context": {"used": self.used, "size": self.size, "first": self.first, **({"shrunk": True} if self.shrunk else {})}}
