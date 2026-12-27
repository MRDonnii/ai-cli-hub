"""Ét svar fra Ollama. Kører som egen proces, så et tryk på stop også stopper modellen.

Får samtalen på standard-input og skriver svaret ud som én JSON-linje ad gangen.
"""
from __future__ import annotations

import base64
import http.client
import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


class OllamaError(Exception):
    pass


def open_url(url: str, path: str, body: dict[str, Any] | None = None, timeout: float = 6, method: str | None = None):
    req = urllib.request.Request(
        f"{url}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            detail = str(json.loads(exc.read(4000)).get("error") or "")
        except (ValueError, AttributeError, OSError):
            detail = ""
        if not detail and exc.code in (404, 405):
            raise OllamaError(f"Der svarer noget på {url}, men det er ikke Ollama.") from None
        raise OllamaError(explain(exc.code, detail)) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise OllamaError(f"Ollama på {url} svarer ikke.") from None
        raise OllamaError(f"Der er ikke forbindelse til Ollama på {url}. Kører den, og må andre maskiner bruge den?") from None


def explain(code: int, detail: str) -> str:
    low = detail.lower()
    if "not found" in low:
        return "Modellen findes ikke længere i Ollama. Vælg en anden model."
    if "memory" in low or "resource" in low:
        return "Der er ikke plads til modellen på maskinen lige nu. Vælg en mindre model, eller giv den kortere hukommelse under Konti og login."
    if code in (401, 403):
        return "Ollama afviste forbindelsen. Adressen kræver et login, som hubben ikke har."
    return f"Ollama meldte en fejl: {detail or f'kode {code}'}"


def call(url: str, path: str, body: dict[str, Any] | None = None, timeout: float = 6, method: str | None = None) -> dict[str, Any]:
    with open_url(url, path, body, timeout, method) as res:
        raw = res.read(8_000_000)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise OllamaError(f"Der svarer noget på {url}, men det er ikke Ollama.") from None
    return data if isinstance(data, dict) else {}


def main() -> int:
    ask = json.loads(sys.stdin.buffer.read())

    def say(**ev: Any) -> None:
        sys.stdout.write(json.dumps(ev, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    messages = []
    for m in ask["messages"]:
        item = {"role": m["role"], "content": m["content"]}
        pics = []
        for p in m.get("image_paths") or []:
            try:
                pics.append(base64.b64encode(Path(p).read_bytes()).decode())
            except OSError:
                continue
        if pics:
            item["images"] = pics
        messages.append(item)
    body: dict[str, Any] = {"model": ask["model"], "messages": messages, "stream": True, "options": {"num_ctx": ask["context"]}}
    if ask["think"] is not None:
        body["think"] = ask["think"]
    try:
        try:
            loaded = {m.get("name") for m in call(ask["url"], "/api/ps", timeout=4).get("models") or []}
        except OllamaError:  # det er kun for at kunne sige, om modellen er klar
            loaded = set()
        if ask["model"] not in loaded:
            say(type="status", text="Gør modellen klar...")
        with open_url(ask["url"], "/api/chat", body, timeout=900) as res:
            for line in res:
                if not line.strip():
                    continue
                ev = json.loads(line)
                if ev.get("error"):
                    raise OllamaError(explain(500, str(ev["error"])))
                msg = ev.get("message") or {}
                if msg.get("thinking"):
                    say(type="thinking", text=msg["thinking"])
                if msg.get("content"):
                    say(type="delta", text=msg["content"])
                if ev.get("done"):
                    read, wrote = ev.get("prompt_eval_count") or 0, ev.get("eval_count") or 0
                    say(type="result", usage={"input_tokens": read, "output_tokens": wrote, "context": {"used": read + wrote, "size": ask["context"], "first": read, "filled": ask.get("filled", 0)}},
                        cut=ev.get("done_reason") == "length")
                    return 0
        raise OllamaError("Forbindelsen til Ollama blev afbrudt midt i svaret.")
    except OllamaError as exc:
        sys.stderr.write(str(exc))
        return 1
    except (http.client.HTTPException, OSError, ValueError):
        sys.stderr.write("Forbindelsen til Ollama blev afbrudt midt i svaret.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
