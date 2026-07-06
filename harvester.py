"""
harvester.py - Crawls listing pages to collect all item URLs.

Supports:
  - Standard paginated sites (next-page button/link)
  - Infinite-scroll sites (scroll-to-last-item trigger)
  
Results are stored in the ScrapeLink table (status=PENDING) via db.py.
"""

from __future__ import annotations

import random
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from rich.console import Console
from rich.progress import Progress, TextColumn, BarColumn

from config import ScrapeConfig, ListingConfig
from db import DB_PATH, insert_links, set_job_status, JobStatus
from fetchers import fetch_page, scroll_and_fetch, FetchError
from logger import get_logger, log_event

log = get_logger(__name__)
console = Console()


def _normalise_url(href: str, prefix: str, base_url: str) -> str:
    """
    Ensure href is an absolute URL.
    Uses item_link_prefix if supplied, otherwise urljoin with the base page URL.
    """
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if prefix:
        return prefix.rstrip("/") + "/" + href.lstrip("/")
    return urljoin(base_url, href)


def _extract_links_from_page(page, lst: ListingConfig, base_url: str) -> list[str]:
    """Extract all item links from a fetched page using the listing selector."""
    links = []
    elements = page.css(lst.item_link_selector)
    for el in elements:
        attr = lst.item_link_attribute
        if attr == "text":
            href = el.text
        else:
            href = el.attrib.get(attr, "")
        if href:
            url = _normalise_url(href.strip(), lst.item_link_prefix, base_url)
            links.append(url)
    return links


def _get_next_page_url(page, lst: ListingConfig, base_url: str) -> str | None:
    """Extract next-page URL if a next-page selector is defined and found."""
    if not lst.next_page_selector:
        return None
    els = page.css(lst.next_page_selector)
    if not els:
        return None
    el = els[0]
    attr = lst.next_page_attribute
    href = el.attrib.get(attr, "") if attr != "text" else el.text
    if not href:
        return None
    return _normalise_url(href.strip(), lst.item_link_prefix, base_url)


def harvest_links(
    job_id: str,
    start_url: str,
    cfg: ScrapeConfig,
    db_path: Path = DB_PATH,
) -> int:
    """
    Harvest all item links from a shop listing page.

    Handles:
      - Paginated sites (next-page link/button)
      - Infinite-scroll sites (DynamicFetcher + scroll-to-last-item)

    Returns total number of unique URLs inserted (including previously stored).
    """
    lst = cfg.listing
    fetcher = cfg.listing_fetcher
    all_links: list[str] = []
    visited_pages: set[str] = set()

    log.info("HARVEST START | job=%s | domain=%s | url=%s", job_id[:8], cfg.site_domain, start_url)
    log.info("Strategy: %s | fetcher: %s", 'scroll' if lst.scroll_trigger else 'pagination', fetcher)
    log_event("HARVEST_START", job_id=job_id, domain=cfg.site_domain, url=start_url, strategy='scroll' if lst.scroll_trigger else 'pagination')

    console.rule(f"[bold cyan]Link Harvest - {cfg.site_domain}")
    console.print(f"  Start URL : {start_url}")
    console.print(f"  Strategy  : {'Scroll (infinite)' if lst.scroll_trigger else 'Pagination'}")
    console.print(f"  Fetcher   : {fetcher}")
    console.print()

    # ── INFINITE SCROLL ────────────────────────────────────────────────────────
    if lst.scroll_trigger:
        page_count = 0
        with Progress(

            TextColumn("[cyan]{task.description}"),
            BarColumn(),
            TextColumn("[green]{task.completed} links"),
            console=console,
        ) as progress:
            task = progress.add_task("Scrolling...", total=None)
            try:
                for page in scroll_and_fetch(
                    start_url,
                    scroll_target_selector=lst.scroll_target_selector,
                    scroll_max_pages=lst.scroll_max_pages,
                ):
                    links = _extract_links_from_page(page, lst, start_url)
                    new = [l for l in links if l not in set(all_links)]
                    all_links.extend(new)
                    page_count += 1
                    log.debug("Scroll #%d | +%d new links | total=%d", page_count, len(new), len(all_links))
                    progress.update(task, description=f"Scroll #{page_count}", completed=len(all_links))

            except FetchError as e:
                log.error("Scroll harvest error: %s", e)
                console.print(f"[red]Scroll error: {e}")

    # ── PAGINATED ─────────────────────────────────────────────────────────────
    else:
        current_url: str | None = start_url
        page_num = 0

        with Progress(

            TextColumn("[cyan]{task.description}"),
            TextColumn("[green]{task.completed} links"),
            console=console,
        ) as progress:
            task = progress.add_task("Page 1", total=None)

            while current_url and page_num < lst.max_pages:
                if current_url in visited_pages:
                    log.warning("Pagination loop detected - stopping. URL: %s", current_url)
                    console.print("[yellow]WARNING Detected pagination loop - stopping.")
                    break
                visited_pages.add(current_url)

                try:
                    page = fetch_page(
                        current_url, fetcher,
                        delay_min=cfg.delay_min, delay_max=cfg.delay_max,
                        max_retries=cfg.max_retries,
                    )
                except FetchError as e:
                    log.error("Page %d fetch failed | %s | %s", page_num + 1, current_url, e)
                    console.print(f"[red]Page fetch failed: {e}")
                    break

                links = _extract_links_from_page(page, lst, current_url)
                if not links:
                    log.warning("No item links on page %d - stopping | %s", page_num + 1, current_url)
                    console.print(f"[yellow]! No item links found on page {page_num + 1}. Stopping.")
                    break

                new = [l for l in links if l not in set(all_links)]
                all_links.extend(new)
                page_num += 1
                log.info("Page %d | +%d links | total=%d | %s", page_num, len(new), len(all_links), current_url)
                progress.update(task, description=f"Page {page_num}", completed=len(all_links))

                next_url = _get_next_page_url(page, lst, current_url)
                if not next_url or next_url == current_url:
                    log.info("Last page reached at page %d", page_num)
                    console.print(f"[green]OK Last page reached at page {page_num}.")
                    break

                current_url = next_url
                time.sleep(random.uniform(cfg.delay_min, cfg.delay_max))

    # ── DEDUP + STORE ─────────────────────────────────────────────────────────
    if not all_links:
        log.error("No links harvested | job=%s | check selector config", job_id[:8])
        log_event("HARVEST_FAILED", job_id=job_id, reason="no links found")
        console.print("[red bold]No links harvested. Check your selector config.")
        return 0

    seen: set[str] = set()
    unique_links = []
    for l in all_links:
        if l not in seen:
            seen.add(l)
            unique_links.append(l)

    total = insert_links(job_id, unique_links, db_path)

    log.info("HARVEST DONE | job=%s | unique=%d | db_total=%d", job_id[:8], len(unique_links), total)
    log_event("HARVEST_DONE", job_id=job_id, domain=cfg.site_domain, unique_links=len(unique_links), db_total=total)

    console.print()
    console.print(f"[bold green]OK Harvest complete - {len(unique_links)} links found, {total} total in DB")
    return total
