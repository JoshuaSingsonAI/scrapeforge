"""
tests/test_db.py — Unit tests for db.py

Tests cover:
  - DB initialisation creates expected tables
  - Job creation, status transitions
  - Link insertion, deduplication, status updates
  - Result saving and retrieval
  - Progress counting
"""

import sqlite3
import tempfile
from pathlib import Path

import pytest
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
import db as DB
from db import (
    init_db, create_job, get_job, set_job_status, update_job_counts,
    insert_links, get_pending_links, mark_link_done, mark_link_retry,
    mark_link_failed, count_links, save_result, get_all_results, list_jobs,
    JobStatus, LinkStatus,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def tmp_db(tmp_path) -> Path:
    """Return a fresh temporary DB path and initialise it."""
    path = tmp_path / "test_scrapeforge.db"
    init_db(db_path=path)
    return path


# ── Tests: init_db ────────────────────────────────────────────────────────────

class TestInitDb:
    def test_creates_db_file(self, tmp_db):
        assert tmp_db.exists()

    def test_creates_tables(self, tmp_db):
        con = sqlite3.connect(tmp_db)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        con.close()
        assert {"scrape_job", "scrape_link", "scrape_result"}.issubset(tables)

    def test_idempotent(self, tmp_db):
        """Running init_db twice must not raise."""
        init_db(db_path=tmp_db)


# ── Tests: create_job / get_job ───────────────────────────────────────────────

class TestCreateJob:
    def test_returns_uuid_string(self, tmp_db):
        job_id = create_job("https://test.com", "test.json", "data/jobs", db_path=tmp_db)
        assert isinstance(job_id, str)
        assert len(job_id) == 36  # UUID4 format

    def test_job_retrievable(self, tmp_db):
        job_id = create_job("https://test.com", "test.json", "data/jobs", db_path=tmp_db)
        row = dict(get_job(job_id, db_path=tmp_db))
        assert row["id"] == job_id
        assert row["target_url"] == "https://test.com"
        assert row["config_file"] == "test.json"
        assert row["status"] == JobStatus.PENDING

    def test_initial_status_pending(self, tmp_db):
        job_id = create_job("https://example.com", "cfg.json", "out/", db_path=tmp_db)
        row = dict(get_job(job_id, db_path=tmp_db))
        assert row["status"] == "PENDING"

    def test_multiple_jobs_listed(self, tmp_db):
        for i in range(3):
            create_job(f"https://site{i}.com", "cfg.json", "out/", db_path=tmp_db)
        jobs = list_jobs(db_path=tmp_db)
        assert len(jobs) == 3


# ── Tests: set_job_status ─────────────────────────────────────────────────────

class TestSetJobStatus:
    def test_status_transitions(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        for status in (JobStatus.RUNNING, JobStatus.PAUSED, JobStatus.DONE):
            set_job_status(jid, status, db_path=tmp_db)
            assert dict(get_job(jid, db_path=tmp_db))["status"] == status

    def test_failed_status(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        set_job_status(jid, JobStatus.FAILED, db_path=tmp_db)
        assert dict(get_job(jid, db_path=tmp_db))["status"] == "FAILED"


# ── Tests: insert_links / get_pending_links ──────────────────────────────────

class TestLinks:
    def test_insert_links_returns_count(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        n = insert_links(jid, ["https://x.com/a", "https://x.com/b"], db_path=tmp_db)
        assert n == 2

    def test_duplicate_links_not_inserted(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        insert_links(jid, ["https://x.com/a"], db_path=tmp_db)
        total = insert_links(jid, ["https://x.com/a", "https://x.com/b"], db_path=tmp_db)
        # insert_links returns total links in job — should be 2 (a + b), not 3
        # The duplicate 'a' is silently skipped by INSERT OR IGNORE
        assert total == 2

    def test_get_pending_links(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        insert_links(jid, [f"https://x.com/{i}" for i in range(5)], db_path=tmp_db)
        pending = get_pending_links(jid, batch=3, db_path=tmp_db)
        assert len(pending) == 3

    def test_mark_link_done(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        insert_links(jid, ["https://x.com/item"], db_path=tmp_db)
        rows = get_pending_links(jid, db_path=tmp_db)
        lid = rows[0]["id"]
        mark_link_done(lid, db_path=tmp_db)
        # Should no longer appear in pending
        pending = get_pending_links(jid, db_path=tmp_db)
        assert all(r["id"] != lid for r in pending)

    def test_mark_link_retry(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        insert_links(jid, ["https://x.com/item"], db_path=tmp_db)
        rows = get_pending_links(jid, db_path=tmp_db)
        lid = rows[0]["id"]
        mark_link_retry(lid, "timeout", db_path=tmp_db)
        # retry count incremented; still in RETRY status
        con = sqlite3.connect(tmp_db)
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM scrape_link WHERE id=?", (lid,)).fetchone()
        con.close()
        assert row["status"] == LinkStatus.RETRY
        assert row["retry_count"] == 1
        assert row["error_msg"] == "timeout"

    def test_mark_link_failed(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        insert_links(jid, ["https://x.com/item"], db_path=tmp_db)
        lid = get_pending_links(jid, db_path=tmp_db)[0]["id"]
        mark_link_failed(lid, "404", db_path=tmp_db)
        con = sqlite3.connect(tmp_db)
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM scrape_link WHERE id=?", (lid,)).fetchone()
        con.close()
        assert row["status"] == LinkStatus.FAILED
        assert row["error_msg"] == "404"


# ── Tests: count_links ────────────────────────────────────────────────────────

class TestCountLinks:
    def test_counts_correct(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        urls = [f"https://x.com/{i}" for i in range(5)]
        insert_links(jid, urls, db_path=tmp_db)

        rows = get_pending_links(jid, db_path=tmp_db)
        mark_link_done(rows[0]["id"], db_path=tmp_db)
        mark_link_failed(rows[1]["id"], "err", db_path=tmp_db)

        counts = count_links(jid, db_path=tmp_db)
        assert counts["total"] == 5
        assert counts["done"] == 1
        assert counts["failed"] == 1
        assert counts["pending"] + counts.get("retry", 0) == 3

    def test_empty_job_counts(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        counts = count_links(jid, db_path=tmp_db)
        assert counts["total"] == 0


# ── Tests: save_result / get_all_results ─────────────────────────────────────

class TestResults:
    def test_save_and_retrieve_result(self, tmp_db):
        import json
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        insert_links(jid, ["https://x.com/item"], db_path=tmp_db)
        lid = get_pending_links(jid, db_path=tmp_db)[0]["id"]

        data = {"title": "Test Item", "price": "$99", "image_urls": "http://img/a.jpg"}
        save_result(lid, json.dumps(data), db_path=tmp_db)

        results = get_all_results(jid, db_path=tmp_db)
        assert len(results) == 1
        row_data = json.loads(results[0]["raw_json"])
        assert row_data["title"] == "Test Item"
        assert row_data["price"] == "$99"

    def test_no_results_returns_empty(self, tmp_db):
        jid = create_job("https://x.com", "c.json", "out/", db_path=tmp_db)
        assert get_all_results(jid, db_path=tmp_db) == []
