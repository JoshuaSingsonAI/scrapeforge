"""
fetchers.py — Thin wrappers around Scrapling fetchers.
Returns a Scrapling Adaptor (parsed page) or raises on failure.

Fetcher Strategy:
  static   → StaticFetcher  (fast, no JS, low overhead)
  stealthy → StealthyFetcher (anti-bot headers + fingerprint spoofing)
  dynamic  → DynamicFetcher  (full Playwright/Chromium, handles JS & scroll)
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Optional

import os
from scrapling import Fetcher, StealthyFetcher, DynamicFetcher
from scrapling.engines.toolbelt.proxy_rotation import ProxyRotator

from logger import get_logger, log_event

log = get_logger(__name__)

# Parse SCRAPEFORGE_PROXIES env var (comma-separated list of proxy URLs)
PROXIES_ENV = os.environ.get("SCRAPEFORGE_PROXIES", "")
PROXIES_LIST = [p.strip() for p in PROXIES_ENV.split(",") if p.strip()]
GLOBAL_ROTATOR = ProxyRotator(proxies=PROXIES_LIST) if PROXIES_LIST else None

if PROXIES_LIST:
    log.info("Initialized ProxyRotator with %d proxies.", len(PROXIES_LIST))


Fetcher.configure(adaptive=True)
StealthyFetcher.configure(adaptive=True)
DynamicFetcher.configure(adaptive=True)

class FetchError(Exception):
    """Raised when a page cannot be fetched after retries."""

_FETCHER_MAP = {
    "static": Fetcher,
    "stealthy": StealthyFetcher,
    "dynamic": DynamicFetcher,
}


def fetch_page(
    url: str,
    fetcher_name: str = "stealthy",
    *,
    delay_min: float = 1.0,
    delay_max: float = 3.0,
    max_retries: int = 3,
    timeout: int = 30,
    headless: bool = True,
):
    """
    Fetch a page synchronously with the specified fetcher strategy.

    Args:
        url:          Target URL.
        fetcher_name: 'static' | 'stealthy' | 'dynamic'
        delay_min/max: Random polite delay between retries (seconds).
        max_retries:  Number of retry attempts on failure.
        timeout:      Seconds before request times out.
        headless:     For DynamicFetcher — whether to run headless.

    Returns:
        Scrapling Adaptor object (parsed HTML page).

    Raises:
        FetchError on exhausted retries.
    """
    builder = _FETCHER_MAP.get(fetcher_name)
    if builder is None:
        raise ValueError(f"Unknown fetcher '{fetcher_name}'. Choose: static, stealthy, dynamic")

    last_exc: Optional[Exception] = None

    for attempt in range(1, max_retries + 2):  # +1 for initial attempt
        try:
            fetcher_class = _FETCHER_MAP.get(fetcher_name)
            log.debug("Fetch attempt %d/%d  [%s]  %s", attempt, max_retries + 1, fetcher_name, url)

            kwargs = {}
            if GLOBAL_ROTATOR:
                kwargs["proxy_rotator"] = GLOBAL_ROTATOR

            if fetcher_name == "dynamic":
                page = fetcher_class.fetch(
                    url,
                    headless=headless,
                    timeout=timeout * 1000,
                    network_idle=True,
                    **kwargs
                )
            elif fetcher_name == "stealthy":
                page = fetcher_class.fetch(url, timeout=timeout * 1000, **kwargs)
            else:
                page = getattr(fetcher_class, "get")(url, timeout=timeout, **kwargs)

            log.debug("Fetch OK  [%s]  %s", fetcher_name, url)
            return page

        except Exception as exc:
            last_exc = exc
            if attempt <= max_retries:
                wait = min(delay_min * (2 ** (attempt - 1)), 60.0)
                jitter = random.uniform(0, delay_min)
                log.warning("Fetch attempt %d failed — retry in %.1fs | %s | %s", attempt, wait + jitter, url, exc)
                log_event("FETCH_RETRY", url=url, attempt=attempt, wait=round(wait + jitter, 1), reason=str(exc))
                time.sleep(wait + jitter)
            continue

    log.error("Fetch FAILED after %d attempts | %s | %s", max_retries + 1, url, last_exc)
    log_event("FETCH_FAILED", url=url, attempts=max_retries + 1, reason=str(last_exc))
    raise FetchError(f"Failed to fetch '{url}' after {max_retries + 1} attempts: {last_exc}")


async def fetch_page_async(
    url: str,
    fetcher_name: str = "stealthy",
    *,
    delay_min: float = 1.0,
    delay_max: float = 3.0,
    max_retries: int = 3,
    timeout: int = 30,
    headless: bool = True,
):
    """
    Async wrapper around fetch_page — runs in a thread executor so blocking
    Scrapling calls don't block the asyncio event loop.
    """
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None,
        lambda: fetch_page(
            url,
            fetcher_name,
            delay_min=delay_min,
            delay_max=delay_max,
            max_retries=max_retries,
            timeout=timeout,
            headless=headless,
        ),
    )


def scroll_and_fetch(
    url: str,
    *,
    scroll_target_selector: Optional[str] = None,
    scroll_max_pages: int = 500,
    timeout: int = 60,
    headless: bool = True,
):
    """
    Use DynamicFetcher to load a page, then repeatedly scroll to the last item
    to trigger infinite-scroll load-more behaviour.

    Yields each page state (Scrapling Adaptor) after each scroll event.
    """
    fetcher_class = _FETCHER_MAP.get("dynamic")
    log.info("Starting infinite scroll | %s", url)

    kwargs = {}
    if GLOBAL_ROTATOR:
        kwargs["proxy_rotator"] = GLOBAL_ROTATOR

    try:
        page = fetcher_class.fetch(url, headless=headless, timeout=timeout * 1000, network_idle=True, **kwargs)
    except Exception as exc:
        log.error("DynamicFetcher initial load failed | %s | %s", url, exc)
        raise FetchError(f"DynamicFetcher failed on '{url}': {exc}") from exc

    yield page

    if not scroll_target_selector:
        return

    seen_count = 0
    for scroll_num in range(scroll_max_pages):
        try:
            last_el = page.css(scroll_target_selector)
            if not last_el:
                log.info("Scroll target not found — stopping at scroll #%d", scroll_num)
                break
            last_el[-1].scroll_into_view()
            time.sleep(random.uniform(1.5, 2.5))

            new_page = fetcher_class.fetch(url, headless=headless, timeout=timeout * 1000, network_idle=True, **kwargs)
            new_count = len(new_page.css(scroll_target_selector))

            if new_count == seen_count:
                log.info("No new items after scroll #%d — end of list", scroll_num + 1)
                log_event("SCROLL_END", url=url, scroll_pages=scroll_num + 1, total_items=seen_count)
                break

            log.debug("Scroll #%d  — %d items visible", scroll_num + 1, new_count)
            seen_count = new_count
            page = new_page
            yield page

        except Exception as exc:
            log.warning("Scroll error at #%d — stopping | %s", scroll_num + 1, exc)
            break
