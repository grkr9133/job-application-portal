"""Shared HTTP client for talking to job boards."""
from __future__ import annotations

import httpx

from . import config


def client(timeout: float = 25.0) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={
            "User-Agent": config.USER_AGENT,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.5",
        },
    )
