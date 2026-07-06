"""
db.py — SQLite database layer for ScrapeForge.
Manages ScrapeJob, ScrapeLink, and ScrapeResult tables.
"""

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Generator, Optional

DB_PATH = Path("data") / "scrapeforge.db"


class JobStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    DONE = "DONE"
    FAILED = "FAILED"


class LinkStatus(str, Enum):
    PENDING = "PENDING"
    DONE = "DONE"
    FAILED = "FAILED"
    RETRY = "RETRY"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


@contextmanager
def get_conn(db_path: Path = DB_PATH) -> Generator[sqlite3.Connection, None, None]:
    """Context manager yielding a WAL-mode SQLite connection."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path = DB_PATH) -> None:
    """Create all tables if they do not yet exist."""
    with get_conn(db_path) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS scrape_job (
                id          TEXT PRIMARY KEY,
                created_at  TEXT NOT NULL,
                updated_at  TEXT NOT NULL,
                target_url  TEXT NOT NULL,
                config_file TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT 'PENDING',
                total_links INTEGER NOT NULL DEFAULT 0,
                done_count  INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                output_dir  TEXT,
                notes       TEXT
            );

            CREATE TABLE IF NOT EXISTS scrape_link (
                id          TEXT PRIMARY KEY,
                job_id      TEXT NOT NULL REFERENCES scrape_job(id) ON DELETE CASCADE,
                url         TEXT NOT NULL,
                status      TEXT NOT NULL DEFAULT 'PENDING',
                retry_count INTEGER NOT NULL DEFAULT 0,
                scraped_at  TEXT,
                error_msg   TEXT,
                UNIQUE(job_id, url)
            );

            CREATE INDEX IF NOT EXISTS idx_link_job_status
                ON scrape_link(job_id, status);

            CREATE TABLE IF NOT EXISTS scrape_result (
                id          TEXT PRIMARY KEY,
                link_id     TEXT NOT NULL REFERENCES scrape_link(id) ON DELETE CASCADE,
                raw_json    TEXT NOT NULL,
                created_at  TEXT NOT NULL
            );
        """)


# ── Job helpers ──────────────────────────────────────────────────────────────

def create_job(target_url: str, config_file: str, output_dir: str, db_path: Path = DB_PATH) -> str:
    job_id = _new_id()
    now = _now()
    with get_conn(db_path) as conn:
        conn.execute(
            """INSERT INTO scrape_job
               (id, created_at, updated_at, target_url, config_file, status, output_dir)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (job_id, now, now, target_url, config_file, JobStatus.PENDING, output_dir),
        )
    return job_id


def get_job(job_id: str, db_path: Path = DB_PATH) -> Optional[sqlite3.Row]:
    with get_conn(db_path) as conn:
        return conn.execute(
            "SELECT * FROM scrape_job WHERE id = ?", (job_id,)
        ).fetchone()


def set_job_status(job_id: str, status: JobStatus, db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE scrape_job SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), job_id),
        )


def update_job_counts(job_id: str, db_path: Path = DB_PATH) -> None:
    """Recompute done_count, failed_count, total_links from link table."""
    with get_conn(db_path) as conn:
        row = conn.execute(
            """SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'DONE'   THEN 1 ELSE 0 END) AS done,
                SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END) AS failed
               FROM scrape_link WHERE job_id = ?""",
            (job_id,),
        ).fetchone()
        conn.execute(
            """UPDATE scrape_job
               SET total_links = ?, done_count = ?, failed_count = ?, updated_at = ?
               WHERE id = ?""",
            (row["total"], row["done"] or 0, row["failed"] or 0, _now(), job_id),
        )


# ── Link helpers ─────────────────────────────────────────────────────────────

def insert_links(job_id: str, urls: list[str], db_path: Path = DB_PATH) -> int:
    """Bulk-insert URLs, silently ignoring duplicates. Returns inserted count."""
    now = _now()
    rows = [(str(uuid.uuid4()), job_id, url, LinkStatus.PENDING, now) for url in urls]
    with get_conn(db_path) as conn:
        conn.executemany(
            """INSERT OR IGNORE INTO scrape_link (id, job_id, url, status, scraped_at)
               VALUES (?, ?, ?, ?, NULL)""",  # scraped_at left NULL on insert
            [(r[0], r[1], r[2], r[3]) for r in rows],
        )
        total = conn.execute(
            "SELECT COUNT(*) FROM scrape_link WHERE job_id = ?", (job_id,)
        ).fetchone()[0]
    return total


def get_pending_links(job_id: str, batch: int = 50, db_path: Path = DB_PATH) -> list[sqlite3.Row]:
    with get_conn(db_path) as conn:
        return conn.execute(
            """SELECT * FROM scrape_link
               WHERE job_id = ? AND status IN ('PENDING', 'RETRY')
               ORDER BY retry_count ASC
               LIMIT ?""",
            (job_id, batch),
        ).fetchall()


def mark_link_done(link_id: str, db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE scrape_link SET status = 'DONE', scraped_at = ? WHERE id = ?",
            (_now(), link_id),
        )


def mark_link_retry(link_id: str, error: str, db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """UPDATE scrape_link
               SET status = 'RETRY', retry_count = retry_count + 1, error_msg = ?
               WHERE id = ?""",
            (error[:500], link_id),
        )


def mark_link_failed(link_id: str, error: str, db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """UPDATE scrape_link
               SET status = 'FAILED', error_msg = ? WHERE id = ?""",
            (error[:500], link_id),
        )


def count_links(job_id: str, db_path: Path = DB_PATH) -> dict:
    with get_conn(db_path) as conn:
        row = conn.execute(
            """SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'PENDING' THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN status = 'RETRY'   THEN 1 ELSE 0 END) AS retry,
                SUM(CASE WHEN status = 'DONE'    THEN 1 ELSE 0 END) AS done,
                SUM(CASE WHEN status = 'FAILED'  THEN 1 ELSE 0 END) AS failed
               FROM scrape_link WHERE job_id = ?""",
            (job_id,),
        ).fetchone()
        return dict(row)


# ── Result helpers ────────────────────────────────────────────────────────────

def save_result(link_id: str, raw_json: str, db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO scrape_result (id, link_id, raw_json, created_at) VALUES (?, ?, ?, ?)",
            (_new_id(), link_id, raw_json, _now()),
        )


def get_all_results(job_id: str, db_path: Path = DB_PATH) -> list[sqlite3.Row]:
    with get_conn(db_path) as conn:
        return conn.execute(
            """SELECT sr.raw_json, sl.url
               FROM scrape_result sr
               JOIN scrape_link sl ON sl.id = sr.link_id
               WHERE sl.job_id = ?
               ORDER BY sr.created_at ASC""",
            (job_id,),
        ).fetchall()


def list_jobs(db_path: Path = DB_PATH) -> list[sqlite3.Row]:
    with get_conn(db_path) as conn:
        return conn.execute(
            "SELECT * FROM scrape_job ORDER BY created_at DESC"
        ).fetchall()
