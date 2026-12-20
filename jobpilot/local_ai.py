"""A free AI model running on your own computer through Ollama (https://ollama.com).
Nothing is sent to the internet and nothing is billed."""
from __future__ import annotations

import json
from typing import Any

import httpx

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5:3b"  # ~2 GB; small enough to run beside the browser on an 8 GB Mac
CONTEXT_TOKENS = 8192
DESCRIPTION_CHARS = 12_000  # small models have short memories: long postings are trimmed


class LocalAIError(Exception):
    pass


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(timeout=timeout)


def status(url: str, model: str) -> dict:
    """{'running': bool, 'installed': bool, 'models': [...]} for the Settings page."""
    try:
        with _client(3) as c:
            r = c.get(f"{url.rstrip('/')}/api/tags")
            r.raise_for_status()
            names = [m.get("name", "") for m in r.json().get("models", [])]
    except (httpx.HTTPError, ValueError):
        return {"running": False, "installed": False, "models": []}
    wanted = model if ":" in model else f"{model}:latest"
    return {"running": True, "installed": wanted in names, "models": names}


def chat(system: str, user: str, *, url: str, model: str, schema: dict | None = None, timeout: float = 900) -> Any:
    body: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": False,
        "options": {"temperature": 0.3, "num_ctx": CONTEXT_TOKENS},
    }
    if schema:
        body["format"] = schema  # Ollama constrains the output to this JSON schema
    try:
        with _client(timeout) as c:
            r = c.post(f"{url.rstrip('/')}/api/chat", json=body)
    except httpx.ConnectError as exc:
        raise LocalAIError("The local AI isn't running. Open the Ollama app (or run `ollama serve`), then try again.") from exc
    except httpx.TimeoutException as exc:
        raise LocalAIError("The local AI took too long to answer. Try a smaller model in Settings.") from exc
    except httpx.HTTPError as exc:
        raise LocalAIError(f"Couldn't reach the local AI: {exc}") from exc
    if r.status_code == 404:
        raise LocalAIError(f"The local model {model} isn't downloaded yet. In a terminal, run: ollama pull {model}")
    if r.status_code >= 400:
        try:
            detail = r.json().get("error") or r.text
        except ValueError:
            detail = r.text
        raise LocalAIError(f"The local AI failed: {detail[:300]}")
    text = ((r.json().get("message") or {}).get("content") or "").strip()
    if schema is None:
        return text
    try:
        return json.loads(text)
    except ValueError as exc:
        raise LocalAIError("The local AI returned an answer JobPilot couldn't read. Try again.") from exc
