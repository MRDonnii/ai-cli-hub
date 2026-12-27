"""Sikkerhedslinjer på alt, hubben svarer: hvem der må vise siden i en ramme, og hvad en side må pege på.

Siden selv bruger scripts skrevet direkte i siden (index.html, download.html og knapper fra chat.js), Mermaid og forhåndsvisninger i
srcdoc-rammer, og sådan en ramme arver reglerne fra siden omkring den. Derfor står der ikke noget om script-src, style-src
eller img-src her: det ville lukke forhåndsvisningerne. Viste filer har deres egne, strammere regler (media.py).

Der sendes med vilje ikke Strict-Transport-Security. Hubben svarer også med http på samme navn og en anden port, og en browser,
der har fået den besked, kan ikke åbne den adresse igen. Så var ejeren låst ude hjemmefra.
"""
from __future__ import annotations

import os
import re
from typing import Any

# Andre sider, der må vise hubben i en ramme, fx et dashboard: AI_HUB_FRAME_ANCESTORS="https://ha.eksempel.dk"
FRAMES = " ".join(x for x in re.split(r"[\s,]+", os.environ.get("AI_HUB_FRAME_ANCESTORS", "")) if re.fullmatch(r"https?://[\w.*-]+(:(\d+|\*))?", x))


def _rules(headers: list[tuple[bytes, bytes]], frames: str) -> list[tuple[bytes, bytes]]:
    there = {k.lower(): v for k, v in headers}
    new = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"same-origin")]
    if not frames:  # den gamle linje kan kun sige "hubben selv", så med andre sider gælder reglen herunder alene
        new.append((b"x-frame-options", b"SAMEORIGIN"))
    if there.get(b"content-type", b"").startswith(b"text/html"):
        who = f"'self' {frames}".strip()
        new.append((b"content-security-policy", f"frame-ancestors {who}; base-uri 'self'; object-src 'none'; form-action 'self'".encode()))
    return [(k, v) for k, v in new if k not in there]


class SecurityHeaders:
    """Sættes på yderst. Det, et svar selv har sat, bliver stående."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def safe(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                own = list(message.get("headers", ()))
                message = {**message, "headers": [*own, *_rules(own, FRAMES)]}
            await send(message)

        await self.app(scope, receive, safe)
