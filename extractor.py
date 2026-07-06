"""
extractor.py - Scrapes individual item detail pages using selector configs.

Features:
  - Applies CSS selectors to extract configured fields
  - Single field: one selector -> one CSV column
  - Multiple field: one selector, ALL matches joined -> one CSV column (images, tags)
  - Composite field: MULTIPLE selectors -> one CSV column (title + subtitle, or image galleries)
  - Scrapling auto_match=True handles element relocation if page layout changes
  - Async batch processing with configurable concurrency
  - Streams results to a JSONL file as they arrive
  - Per-item retry via db.py helpers
"""

from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Optional

import orjson
from rich.console import Console
from rich.live import Live
from rich.table import Table

from config import ScrapeConfig, FieldSelector
from db import (
    DB_PATH, get_pending_links, mark_link_done, mark_link_retry,
    mark_link_failed, save_result, update_job_counts,
)
from fetchers import fetch_page_async
from logger import get_logger, log_event

log = get_logger(__name__)
console = Console()


def _get_attr(el, attribute: str) -> Optional[str]:
    """Get text, html, or named attribute from a Scrapling element."""
    if attribute == "text":
        return el.text
    if attribute == "html":
        try:
            return el.html
        except AttributeError:
            return el.get()
    return el.attrib.get(attribute)

import re

def _apply_regex(val: Optional[str], regex: Optional[str]) -> Optional[str]:
    if not val or not regex:
        return val
    try:
        m = re.search(regex, val)
        if m:
            return m.group(1) if len(m.groups()) > 0 else m.group(0)
    except Exception as e:
        log.warning("Regex error: %s", e)
    return None


def _extract_from_selector(page, selector: str, fs: FieldSelector) -> list[str]:
    """
    Extract values from a single CSS selector.
    If fs.multiple=True, collect ALL matching elements.
    If fs.multiple=False, collect only the first match.
    """
    values = []
    if fs.multiple:
        for el in page.css(selector):
            val = _apply_regex(_get_attr(el, fs.attribute), fs.regex)
            if val:
                v = val.strip() if fs.strip else val
                if v:
                    values.append(v)
    else:
        els = page.css(selector)
        if els:
            el = els[0]
            val = _apply_regex(_get_attr(el, fs.attribute), fs.regex)
            if val:
                v = val.strip() if fs.strip else val
                if v:
                    values.append(v)
    return values


def _extract_field(page, fs: FieldSelector) -> str:
    """
    Extract a field value from page, routing to composite or single logic.

    Composite fields (fs.selectors non-empty):
        Run each selector, collect all values, join with fs.separator.
        Useful for: merging title+subtitle into one column, or collecting
        all image URLs from multiple image containers into one cell.

    Single fields (fs.selector):
        - multiple=False -> first match only (e.g. price, title)
        - multiple=True  -> all matches joined (e.g. image gallery, tags)
    """
    all_values: list[str] = []

    if fs.is_composite:
        # Composite: run each selector and collect results
        for sel in fs.selectors:
            try:
                all_values.extend(_extract_from_selector(page, sel, fs))
            except Exception:
                pass  # Skip broken selectors silently
    else:
        # Single selector
        try:
            all_values.extend(_extract_from_selector(page, fs.selector, fs))
        except Exception:
            pass

    return fs.separator.join(all_values)


def _extract_item(page, url: str, cfg: ScrapeConfig) -> dict:
    """Run all field selectors against a parsed page, return result dict."""
    result = {"_url": url}
    for fs in cfg.detail:
        try:
            result[fs.field] = _extract_field(page, fs)
        except Exception:
            result[fs.field] = ""  # Never crash on a single field failure
    return result



async def _process_link(
    link_row,
    cfg: ScrapeConfig,
    jsonl_path: Path,
    db_path: Path,
    semaphore: asyncio.Semaphore,
    stats: dict,
) -> None:
    link_id = link_row["id"]
    url = link_row["url"]
    retry_count = link_row["retry_count"]

    async with semaphore:
        await asyncio.sleep(random.uniform(cfg.delay_min, cfg.delay_max))

        try:
            page = await fetch_page_async(
                url, cfg.fetcher,
                delay_min=cfg.delay_min, delay_max=cfg.delay_max,
                max_retries=0,
            )
        except Exception as exc:
            if retry_count < cfg.max_retries:
                mark_link_retry(link_id, str(exc), db_path)
                stats["retry"] += 1
                log.warning("RETRY  #%d | %s | %s", retry_count + 1, url, exc)
                log_event("ITEM_RETRY", url=url, attempt=retry_count + 1, reason=str(exc))
            else:
                mark_link_failed(link_id, str(exc), db_path)
                stats["failed"] += 1
                log.error("FAILED | %s | %s", url, exc)
                log_event("ITEM_FAILED", url=url, attempts=retry_count + 1, reason=str(exc))
            return

        try:
            result = _extract_item(page, url, cfg)
        except Exception as exc:
            mark_link_failed(link_id, f"Extraction error: {exc}", db_path)
            stats["failed"] += 1
            log.error("EXTRACT ERROR | %s | %s", url, exc)
            log_event("ITEM_FAILED", url=url, reason=f"extraction: {exc}")
            return

        filled = sum(1 for v in result.values() if v and v != url)
        raw_json = orjson.dumps(result).decode("utf-8")
        save_result(link_id, raw_json, db_path)
        mark_link_done(link_id, db_path)

        with open(jsonl_path, "ab") as fh:
            fh.write(orjson.dumps(result) + b"\n")

        stats["done"] += 1
        log.debug("DONE | fields=%d | %s", filled, url)
        log_event("ITEM_DONE", url=url, fields_filled=filled)


def _make_status_table(stats: dict, job_id: str) -> Table:
    t = Table(title=f"Extracting - Job {job_id[:8]}...", show_header=True)
    t.add_column("Metric", style="cyan")
    t.add_column("Count", style="bold")
    t.add_row("OK Done", str(stats["done"]))
    t.add_row("Retry", str(stats["retry"]))
    t.add_row("Failed", str(stats["failed"]))
    t.add_row("Pending", str(stats["pending"]))
    return t


def extract_all(
    job_id: str,
    cfg: ScrapeConfig,
    output_dir: Path,
    db_path: Path = DB_PATH,
    batch_size: int = 100,
) -> Path:
    """
    Extract data from all pending item links for a job.
    Processes links in batches, streams results to JSONL, handles retries.
    Returns path to the JSONL buffer file.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "results_buffer.jsonl"

    stats = {"done": 0, "retry": 0, "failed": 0, "pending": 0}
    semaphore = asyncio.Semaphore(cfg.concurrency)

    log.info("EXTRACT START | job=%s | domain=%s | concurrency=%d", job_id[:8], cfg.site_domain, cfg.concurrency)
    log_event("EXTRACT_START", job_id=job_id, domain=cfg.site_domain, concurrency=cfg.concurrency)
    console.rule(f"[bold cyan]Item Extraction - {cfg.site_domain}")

    async def run_batch():
        while True:
            pending = get_pending_links(job_id, batch=batch_size, db_path=db_path)
            stats["pending"] = len(pending)
            if not pending:
                break
            tasks = [
                _process_link(row, cfg, jsonl_path, db_path, semaphore, stats)
                for row in pending
            ]
            await asyncio.gather(*tasks)
            update_job_counts(job_id, db_path)

    with Live(console=console, refresh_per_second=2) as live:
        loop = asyncio.new_event_loop()
        async def run_with_display():
            task = asyncio.create_task(run_batch())
            while not task.done():
                live.update(_make_status_table(stats, job_id))
                await asyncio.sleep(0.5)
            await task
            live.update(_make_status_table(stats, job_id))

        loop.run_until_complete(run_with_display())
        loop.close()

    log.info(
        "EXTRACT DONE | job=%s | done=%d | retry=%d | failed=%d",
        job_id[:8], stats["done"], stats["retry"], stats["failed"]
    )
    log_event(
        "EXTRACT_DONE", job_id=job_id, domain=cfg.site_domain,
        done=stats["done"], retry=stats["retry"], failed=stats["failed"]
    )
    console.print()
    console.print(
        f"[bold green]OK Extraction done - "
        f"{stats['done']} succeeded, {stats['retry']} retried, {stats['failed']} failed"
    )
    return jsonl_path
