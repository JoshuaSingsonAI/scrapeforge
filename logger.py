"""
logger.py — Centralised logging for ScrapeForge.

All modules import get_logger() from here. Writes to:
  - Console: INFO and above (coloured via Rich)
  - data/logs/scrapeforge.log: DEBUG and above (rotating, keeps last 5 × 5 MB)
  - data/logs/scrapeforge_errors.log: WARNING and above only (never rotated away)

Usage in any module:
    from logger import get_logger
    log = get_logger(__name__)
    log.info("Harvesting page %d", page_num)
    log.error("Failed to fetch %s: %s", url, exc)

Structured event helpers (write JSON lines to a separate events file):
    from logger import log_event
    log_event("ITEM_DONE", job_id=job_id, url=url, fields=5)
    log_event("ITEM_FAILED", job_id=job_id, url=url, reason=str(exc))
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ── Log directory ─────────────────────────────────────────────────────────────
LOG_DIR = Path("data") / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

MAIN_LOG     = LOG_DIR / "scrapeforge.log"         # All levels, rotating
ERROR_LOG    = LOG_DIR / "scrapeforge_errors.log"  # Warnings + errors only
EVENTS_JSONL = LOG_DIR / "events.jsonl"            # Structured JSON events


# ── Formatter ─────────────────────────────────────────────────────────────────
_FMT = "%(asctime)s | %(levelname)-8s | %(name)-18s | %(message)s"
_DATE_FMT = "%Y-%m-%d %H:%M:%S"


class _ColorFormatter(logging.Formatter):
    """ANSI-coloured formatter for console output."""
    COLORS = {
        logging.DEBUG:    "\033[36m",   # Cyan
        logging.INFO:     "\033[32m",   # Green
        logging.WARNING:  "\033[33m",   # Yellow
        logging.ERROR:    "\033[31m",   # Red
        logging.CRITICAL: "\033[35m",   # Magenta
    }
    RESET = "\033[0m"

    def format(self, record: logging.LogRecord) -> str:
        color = self.COLORS.get(record.levelno, "")
        msg = super().format(record)
        return f"{color}{msg}{self.RESET}"


# ── Root setup (runs once on first import) ────────────────────────────────────
def _setup_root_logger() -> None:
    root = logging.getLogger("scrapeforge")
    if root.handlers:
        return  # Already configured

    root.setLevel(logging.DEBUG)

    # ── File handler: rotating, all levels ───────────────────────────────────
    file_handler = logging.handlers.RotatingFileHandler(
        MAIN_LOG,
        maxBytes=5 * 1024 * 1024,  # 5 MB per file
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_FMT, _DATE_FMT))

    # ── File handler: errors only, never rotated ──────────────────────────────
    error_handler = logging.FileHandler(ERROR_LOG, encoding="utf-8")
    error_handler.setLevel(logging.WARNING)
    error_handler.setFormatter(logging.Formatter(_FMT, _DATE_FMT))

    # ── Console handler: INFO and above, coloured ─────────────────────────────
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(_ColorFormatter(_FMT, _DATE_FMT))

    root.addHandler(file_handler)
    root.addHandler(error_handler)
    root.addHandler(console_handler)

    # Suppress noisy 3rd-party loggers
    for noisy in ["urllib3", "httpx", "httpcore", "asyncio", "playwright"]:
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Write session separator
    root.info("=" * 60)
    root.info("SESSION START  %s", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"))
    root.info("=" * 60)


_setup_root_logger()


# ── Public API ────────────────────────────────────────────────────────────────
def get_logger(name: str) -> logging.Logger:
    """
    Return a child logger under the 'scrapeforge' namespace.
    Usage: log = get_logger(__name__)
    """
    # Strip leading module path prefixes for cleaner names
    short = name.split(".")[-1]
    return logging.getLogger(f"scrapeforge.{short}")


def log_event(event: str, **kwargs: Any) -> None:
    """
    Write a structured JSON event to data/logs/events.jsonl.

    Every event gets a UTC timestamp automatically.
    Events can be filtered/grepped for analysis:
        grep ITEM_FAILED data/logs/events.jsonl | python -m json.tool

    Args:
        event:   Event type string, e.g. "ITEM_DONE", "HARVEST_PAGE", "EXPORT_DONE"
        **kwargs: Any extra data fields to include.
    """
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **kwargs,
    }
    try:
        with open(EVENTS_JSONL, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except Exception:
        pass  # Never crash because of a log write failure


def log_exception(log: logging.Logger, msg: str, exc: Exception) -> None:
    """Log an exception with full traceback to file but one-liner to console."""
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log.error("%s: %s", msg, exc)
    # Only write full traceback to the file handler
    for h in logging.getLogger("scrapeforge").handlers:
        if isinstance(h, (logging.FileHandler, logging.handlers.RotatingFileHandler)):
            record = logging.LogRecord(
                name=log.name, level=logging.ERROR,
                pathname="", lineno=0,
                msg=f"{msg} TRACEBACK:\n{tb}",
                args=(), exc_info=None,
            )
            h.emit(record)
