"""Hvor meget af samtalen agenten har i hukommelsen lige nu. Tallene kommer fra agenten selv og gemmes sammen med svaret."""
from __future__ import annotations

from typing import Any

from app import changes

_READ = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")


class ContextUse:
    def __init__(self) -> None:
        self.used = self.size = 0
        self._model = ""

    def _count(self, usage: Any) -> None:
        # Hvert kald læser hele samtalen igen. Derfor er det sidste kald det rigtige tal, ikke summen af dem.
        if isinstance(usage, dict):
            self.used = sum(int(usage.get(k) or 0) for k in _READ) or self.used

    def claude(self, ev: dict[str, Any]) -> None:
        if ev.get("parent_tool_use_id"):
            return  # en hjælper har sin egen hukommelse
        kind = ev.get("type")
        if kind == "assistant":
            msg = ev.get("message") or {}
            self._count(msg.get("usage"))
            if not str(msg.get("model") or "").startswith("<"):
                self._model = str(msg.get("model") or self._model)
        elif kind == "stream_event" and (ev.get("event") or {}).get("type") == "message_delta":
            usage = ev["event"].get("usage") or {}
            if usage.get("input_tokens") is not None:  # ældre udgaver melder kun det skrevne her
                self._count(usage)
        elif kind == "result":
            calls = (ev.get("usage") or {}).get("iterations")
            if isinstance(calls, list) and calls:
                self._count(calls[-1])
            for name, m in (ev.get("modelUsage") or {}).items():
                if self._model and str(name).split("[")[0] == self._model.split("[")[0] and isinstance(m, dict):
                    self.size = int(m.get("contextWindow") or 0) or self.size

    def codex(self, provider: str, session: str) -> None:
        """Codex skriver kun hukommelsen i sin egen fil om samtalen."""
        for line in changes._tail(changes.codex_log(provider, session), b'"token_count"', size=400_000):
            info = (line.get("payload") or {}).get("info")
            if isinstance(info, dict):
                self.used = int((info.get("last_token_usage") or {}).get("total_tokens") or 0) or self.used
                self.size = int(info.get("model_context_window") or 0) or self.size

    def on(self, usage: dict[str, Any]) -> dict[str, Any]:
        return {**usage, "context": {"used": self.used, "size": self.size}} if self.used else usage
