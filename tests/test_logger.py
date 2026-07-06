"""
tests/test_logger.py — Unit tests for logger.py.

Tests:
  - get_logger returns a properly namespaced Logger
  - log_event writes valid JSON lines to events.jsonl
  - log_event includes required fields (ts, event)
  - log_event never raises even with bad data
  - log_exception does not propagate
"""
import json
import logging
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


# ─────────────────────────────────────────────────────────────
# get_logger
# ─────────────────────────────────────────────────────────────

class TestGetLogger:
    def test_returns_logger_instance(self):
        from logger import get_logger
        log = get_logger("test_module")
        assert isinstance(log, logging.Logger)

    def test_logger_name_prefixed_with_scrapeforge(self):
        from logger import get_logger
        log = get_logger("harvester")
        assert log.name == "scrapeforge.harvester"

    def test_logger_strips_dotted_path(self):
        """get_logger(__name__) inside a package should use just the last part."""
        from logger import get_logger
        log = get_logger("tests.test_logger")
        assert log.name == "scrapeforge.test_logger"

    def test_same_name_returns_same_logger(self):
        from logger import get_logger
        a = get_logger("harvester")
        b = get_logger("harvester")
        assert a is b

    def test_logger_has_handlers(self):
        """Root scrapeforge logger should have file + console handlers."""
        root = logging.getLogger("scrapeforge")
        assert len(root.handlers) > 0

    def test_logger_propagates_to_root(self):
        from logger import get_logger
        log = get_logger("test_propagation")
        # Child loggers propagate by default
        assert log.propagate is True


# ─────────────────────────────────────────────────────────────
# log_event
# ─────────────────────────────────────────────────────────────

class TestLogEvent:
    def test_writes_to_events_jsonl(self, tmp_path, monkeypatch):
        """log_event should append a JSON line to EVENTS_JSONL."""
        import logger as lg_module
        fake_events = tmp_path / "events.jsonl"
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", fake_events)

        from logger import log_event
        log_event("TEST_EVENT", job_id="abc-123", url="https://example.com")

        assert fake_events.exists()
        lines = fake_events.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1

    def test_event_is_valid_json(self, tmp_path, monkeypatch):
        import logger as lg_module
        fake_events = tmp_path / "events.jsonl"
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", fake_events)

        from logger import log_event
        log_event("ITEM_DONE", url="https://example.com/1", fields=5)

        line = fake_events.read_text(encoding="utf-8").strip()
        data = json.loads(line)
        assert isinstance(data, dict)

    def test_event_has_ts_field(self, tmp_path, monkeypatch):
        import logger as lg_module
        fake_events = tmp_path / "events.jsonl"
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", fake_events)

        from logger import log_event
        log_event("HARVEST_START", job_id="xyz")

        data = json.loads(fake_events.read_text(encoding="utf-8").strip())
        assert "ts" in data
        assert "T" in data["ts"]  # ISO format: 2026-02-26T...

    def test_event_has_event_field(self, tmp_path, monkeypatch):
        import logger as lg_module
        fake_events = tmp_path / "events.jsonl"
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", fake_events)

        from logger import log_event
        log_event("FETCH_RETRY", url="https://example.com", attempt=2)

        data = json.loads(fake_events.read_text(encoding="utf-8").strip())
        assert data["event"] == "FETCH_RETRY"

    def test_kwargs_included_in_event(self, tmp_path, monkeypatch):
        import logger as lg_module
        fake_events = tmp_path / "events.jsonl"
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", fake_events)

        from logger import log_event
        log_event("ITEM_FAILED", url="https://example.com/bad", reason="timeout", attempts=3)

        data = json.loads(fake_events.read_text(encoding="utf-8").strip())
        assert data["url"] == "https://example.com/bad"
        assert data["reason"] == "timeout"
        assert data["attempts"] == 3

    def test_multiple_events_each_on_own_line(self, tmp_path, monkeypatch):
        import logger as lg_module
        fake_events = tmp_path / "events.jsonl"
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", fake_events)

        from logger import log_event
        log_event("EVENT_A", n=1)
        log_event("EVENT_B", n=2)
        log_event("EVENT_C", n=3)

        lines = fake_events.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 3
        events = [json.loads(l)["event"] for l in lines]
        assert events == ["EVENT_A", "EVENT_B", "EVENT_C"]

    def test_non_serialisable_value_does_not_crash(self, tmp_path, monkeypatch):
        """log_event uses default=str so non-JSON-serialisable values should not raise."""
        import logger as lg_module
        fake_events = tmp_path / "events.jsonl"
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", fake_events)

        from logger import log_event
        from pathlib import Path as P
        # Path objects are not JSON-serialisable by default
        log_event("WEIRD_EVENT", path=P("/some/path"))
        # If we reach here, no crash
        assert fake_events.exists()

    def test_write_failure_does_not_crash(self, monkeypatch):
        """log_event silently swallows I/O errors."""
        import logger as lg_module
        # Point to a directory path (can't open a dir as a file)
        monkeypatch.setattr(lg_module, "EVENTS_JSONL", Path("/"))

        from logger import log_event
        # Should not raise
        log_event("TEST", foo="bar")


# ─────────────────────────────────────────────────────────────
# log_exception
# ─────────────────────────────────────────────────────────────

class TestLogException:
    def test_does_not_propagate_exception(self):
        from logger import get_logger, log_exception
        log = get_logger("test_exc")
        exc = ValueError("something went wrong")
        # Should not raise
        log_exception(log, "Unit test exception", exc)

    def test_accepts_exception_without_traceback(self):
        from logger import get_logger, log_exception
        log = get_logger("test_exc2")
        exc = RuntimeError("bare error")
        log_exception(log, "Testing bare exception", exc)
