"""Polite HTTP fetching with an on-disk cache, so every page is downloaded at most once."""

import hashlib
import time
from pathlib import Path

import httpx

USER_AGENT = "usi-compass-student-project/0.1 (USI Data Design and Modeling course)"
_NOT_FOUND_MARKER = "__not_found__"


class PageNotFoundError(Exception):
    """The server answered 404. Cached too, so the URL is not requested again."""


class CachedFetcher:
    """Fetches URLs as text, caching each response body under `cache_dir`.

    Network requests are spaced at least `min_interval_seconds` apart.
    Cached pages are returned without any delay.
    `secret_params` (e.g. an API key) are sent with every request but kept out of the cache key,
    so the cache stays valid with or without them.
    """

    def __init__(
        self,
        cache_dir: Path,
        min_interval_seconds: float = 0.5,
        max_retries: int = 3,
        secret_params: dict[str, str] | None = None,
    ) -> None:
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._min_interval_seconds = min_interval_seconds
        self._max_retries = max_retries
        self._last_request_at = 0.0
        self._secret_params = secret_params or {}
        self._client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=30.0,
        )
        self.network_requests = 0

    def get_text(self, url: str) -> str:
        cache_file = self._cache_path(url)
        if cache_file.exists():
            body = cache_file.read_text(encoding="utf-8")
        else:
            body = self._download(url)
            cache_file.write_text(body, encoding="utf-8")

        if body == _NOT_FOUND_MARKER:
            raise PageNotFoundError(url)
        return body

    def close(self) -> None:
        self._client.close()

    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return self._cache_dir / f"{digest}.cache"

    def _download(self, url: str) -> str:
        for attempt in range(1, self._max_retries + 1):
            self._wait_for_rate_limit()
            try:
                # Merge into the URL's own query; client-level params would replace it.
                response = self._client.get(httpx.URL(url).copy_merge_params(self._secret_params))
                self.network_requests += 1
                if response.status_code == 404:
                    return _NOT_FOUND_MARKER
                response.raise_for_status()
                return response.text
            except httpx.HTTPError as error:
                if attempt == self._max_retries:
                    raise
                time.sleep(_backoff_seconds(error, attempt))
        raise AssertionError("unreachable")

    def _wait_for_rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self._min_interval_seconds:
            time.sleep(self._min_interval_seconds - elapsed)
        self._last_request_at = time.monotonic()


def _backoff_seconds(error: httpx.HTTPError, attempt: int) -> float:
    """Honour the server's Retry-After on 429 (rate limited); otherwise back off exponentially."""
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429:
        retry_after = error.response.headers.get("Retry-After", "")
        return float(retry_after) if retry_after.isdigit() else 15.0 * attempt
    return 2.0**attempt
