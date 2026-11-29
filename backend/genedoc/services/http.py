"""Shared async HTTP client with an on-disk response cache.

The cache makes runs reproducible and keeps us inside public API rate limits.
Delete data/cache/ to refresh.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any

import httpx

from ..config import settings

_client: httpx.AsyncClient | None = None
_locks: dict[str, asyncio.Semaphore] = {}

# Polite concurrency per host (NCBI allows 3 req/s without a key).
HOST_LIMITS = {"eutils.ncbi.nlm.nih.gov": 2, "rest.ensembl.org": 4, "gnomad.broadinstitute.org": 2}


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=15.0),
            headers={"User-Agent": "genedoc-prototype/0.1 (research)"},
            follow_redirects=True,
        )
    return _client


def _cache_path(key: str):
    d = settings.data_dir / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.json"


async def request_json(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    headers: dict[str, str] | None = None,
    cache: bool = True,
    as_text: bool = False,
) -> Any:
    key = json.dumps([method, url, params, json_body], sort_keys=True, default=str)
    path = _cache_path(key)
    if cache and path.exists():
        return json.loads(path.read_text())

    host = httpx.URL(url).host
    sem = _locks.setdefault(host, asyncio.Semaphore(HOST_LIMITS.get(host, 4)))
    async with sem:
        for attempt in range(4):
            resp = await client().request(method, url, params=params, json=json_body, headers=headers)
            if resp.status_code in (429, 502, 503, 504):
                wait = float(resp.headers.get("Retry-After", 1.5 * (attempt + 1)))
                await asyncio.sleep(min(wait, 10))
                continue
            resp.raise_for_status()
            break
        else:
            resp.raise_for_status()
    data = resp.text if as_text else resp.json()
    if cache:
        path.write_text(json.dumps(data))
    return data
