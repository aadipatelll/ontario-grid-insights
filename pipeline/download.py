"""HTTP download of IESO public reports with retries and exponential backoff."""

import logging
import time
from collections.abc import Callable

import requests

from pipeline.config import get_settings

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class DownloadError(RuntimeError):
    """Raised when a report cannot be downloaded after all retries."""


class ReportNotFoundError(DownloadError):
    """Raised on HTTP 404, e.g. a day-ahead report that is not published yet."""


def download_report(
    url: str,
    *,
    session: requests.Session | None = None,
    max_attempts: int | None = None,
    backoff_s: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> bytes:
    """Fetch ``url`` and return the raw body, retrying transient failures."""
    settings = get_settings()
    attempts = max_attempts or settings.http_max_attempts
    backoff = settings.http_backoff_s if backoff_s is None else backoff_s
    http = session or requests.Session()
    headers = {"User-Agent": settings.user_agent}

    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = http.get(url, headers=headers, timeout=settings.http_timeout_s)
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_error = exc
        else:
            if response.status_code == 404:
                raise ReportNotFoundError(f"Report not found: {url}")
            if response.status_code not in RETRYABLE_STATUS:
                if not response.ok:
                    raise DownloadError(f"HTTP {response.status_code} for {url}")
                return response.content
            last_error = DownloadError(f"HTTP {response.status_code} for {url}")

        if attempt < attempts:
            delay = backoff * 2 ** (attempt - 1)
            logger.warning(
                "Download failed (%s), retry %d/%d in %.1fs",
                last_error,
                attempt,
                attempts - 1,
                delay,
            )
            sleep(delay)

    raise DownloadError(f"Giving up on {url} after {attempts} attempts: {last_error}")
