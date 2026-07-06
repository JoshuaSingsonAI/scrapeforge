"""
tests/test_fetchers.py — Unit tests for fetchers.py

Covers:
  • ProxyRotator init from env var (existing 3 tests, kept)
  • _FETCHER_MAP class types (existing 1 test, kept)
  • FetchError                   — is an Exception subclass
  • fetch_page unknown fetcher   — raises ValueError immediately
  • fetch_page success path      — calls correct fetcher method, returns page
  • fetch_page retry on failure  — retries max_retries times then raises FetchError
  • fetch_page no retries        — max_retries=0 means only one attempt
  • fetch_page proxy forwarded   — proxy_rotator kwarg passed when GLOBAL_ROTATOR set
  • fetch_page_async             — delegates to fetch_page via executor (mocked)
"""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


# ── helpers ───────────────────────────────────────────────────────────────────

def _reload_fetchers(proxies: str = ""):
    """Reload fetchers module with a given SCRAPEFORGE_PROXIES env value."""
    os.environ["SCRAPEFORGE_PROXIES"] = proxies
    import fetchers
    importlib.reload(fetchers)
    return fetchers


# ══════════════════════════════════════════════════════════════════════════════
# ProxyRotator init (existing tests — kept for regression)
# ══════════════════════════════════════════════════════════════════════════════

class TestProxyRotatorInit:
    def test_no_proxies_gives_none_rotator(self):
        f = _reload_fetchers("")
        assert f.GLOBAL_ROTATOR is None

    def test_two_proxies_gives_rotator_with_two(self):
        f = _reload_fetchers("http://1.1.1.1:80,http://2.2.2.2:80")
        assert f.GLOBAL_ROTATOR is not None
        assert len(f.GLOBAL_ROTATOR.proxies) == 2

    def test_blank_entries_ignored(self):
        f = _reload_fetchers("   , ,")
        assert f.GLOBAL_ROTATOR is None


# ══════════════════════════════════════════════════════════════════════════════
# Fetcher class map
# ══════════════════════════════════════════════════════════════════════════════

class TestFetcherClassMap:
    def test_map_contains_all_three_keys(self):
        f = _reload_fetchers("")
        assert set(f._FETCHER_MAP.keys()) == {"static", "stealthy", "dynamic"}

    def test_map_values_are_scrapling_classes(self):
        f = _reload_fetchers("")
        from scrapling import Fetcher, StealthyFetcher, DynamicFetcher
        assert f._FETCHER_MAP["static"] is Fetcher
        assert f._FETCHER_MAP["stealthy"] is StealthyFetcher
        assert f._FETCHER_MAP["dynamic"] is DynamicFetcher


# ══════════════════════════════════════════════════════════════════════════════
# FetchError
# ══════════════════════════════════════════════════════════════════════════════

class TestFetchError:
    def test_is_exception_subclass(self):
        from fetchers import FetchError
        assert issubclass(FetchError, Exception)

    def test_can_be_raised_and_caught(self):
        from fetchers import FetchError
        with pytest.raises(FetchError, match="test message"):
            raise FetchError("test message")

    def test_carries_message(self):
        from fetchers import FetchError
        err = FetchError("url failed after 3 attempts")
        assert "url failed" in str(err)


# ══════════════════════════════════════════════════════════════════════════════
# fetch_page — argument validation
# ══════════════════════════════════════════════════════════════════════════════

class TestFetchPageValidation:
    def setup_method(self):
        _reload_fetchers("")
        from fetchers import fetch_page
        self.fetch_page = fetch_page

    def test_unknown_fetcher_raises_value_error(self):
        with pytest.raises(ValueError, match="Unknown fetcher"):
            self.fetch_page("http://example.com", fetcher_name="bogus")

    def test_unknown_fetcher_error_mentions_valid_options(self):
        with pytest.raises(ValueError, match="static|stealthy|dynamic"):
            self.fetch_page("http://example.com", fetcher_name="bad")


# ══════════════════════════════════════════════════════════════════════════════
# fetch_page — success path
# ══════════════════════════════════════════════════════════════════════════════

class TestFetchPageSuccess:
    def setup_method(self):
        _reload_fetchers("")

    def test_static_fetcher_uses_get_method(self):
        """static fetcher uses .get() not .fetch()"""
        import fetchers
        mock_page = MagicMock()
        with patch.object(fetchers._FETCHER_MAP["static"], "get", return_value=mock_page) as mock_get:
            result = fetchers.fetch_page("http://example.com", "static", max_retries=0)
        assert result is mock_page
        mock_get.assert_called_once()

    def test_stealthy_fetcher_uses_fetch_method(self):
        import fetchers
        mock_page = MagicMock()
        with patch.object(fetchers._FETCHER_MAP["stealthy"], "fetch", return_value=mock_page) as mock_fetch:
            result = fetchers.fetch_page("http://example.com", "stealthy", max_retries=0)
        assert result is mock_page
        mock_fetch.assert_called_once()

    def test_dynamic_fetcher_uses_fetch_method(self):
        import fetchers
        mock_page = MagicMock()
        with patch.object(fetchers._FETCHER_MAP["dynamic"], "fetch", return_value=mock_page) as mock_fetch:
            result = fetchers.fetch_page("http://example.com", "dynamic", max_retries=0)
        assert result is mock_page
        mock_fetch.assert_called_once()

    def test_stealthy_fetch_passes_url(self):
        import fetchers
        mock_page = MagicMock()
        with patch.object(fetchers._FETCHER_MAP["stealthy"], "fetch", return_value=mock_page) as mock_fetch:
            fetchers.fetch_page("http://example.com/test", "stealthy", max_retries=0)
        args = mock_fetch.call_args[0]
        assert "http://example.com/test" in args

    def test_dynamic_fetch_passes_headless_true_by_default(self):
        import fetchers
        mock_page = MagicMock()
        with patch.object(fetchers._FETCHER_MAP["dynamic"], "fetch", return_value=mock_page) as mock_fetch:
            fetchers.fetch_page("http://example.com", "dynamic", max_retries=0)
        kwargs = mock_fetch.call_args[1]
        assert kwargs.get("headless") is True

    def test_dynamic_fetch_passes_headless_false_when_set(self):
        import fetchers
        mock_page = MagicMock()
        with patch.object(fetchers._FETCHER_MAP["dynamic"], "fetch", return_value=mock_page) as mock_fetch:
            fetchers.fetch_page("http://example.com", "dynamic", max_retries=0, headless=False)
        kwargs = mock_fetch.call_args[1]
        assert kwargs.get("headless") is False


# ══════════════════════════════════════════════════════════════════════════════
# fetch_page — retry and failure
# ══════════════════════════════════════════════════════════════════════════════

class TestFetchPageRetry:
    def setup_method(self):
        _reload_fetchers("")

    @patch("time.sleep")  # suppress actual sleeping
    def test_raises_fetch_error_after_exhausting_retries(self, mock_sleep):
        import fetchers
        from fetchers import FetchError
        with patch.object(
            fetchers._FETCHER_MAP["stealthy"], "fetch",
            side_effect=Exception("connection refused"),
        ):
            with pytest.raises(FetchError, match="Failed to fetch"):
                fetchers.fetch_page("http://fail.example", "stealthy", max_retries=2)

    @patch("time.sleep")
    def test_retries_correct_number_of_times(self, mock_sleep):
        import fetchers
        from fetchers import FetchError
        mock_fetch = MagicMock(side_effect=Exception("timeout"))
        with patch.object(fetchers._FETCHER_MAP["stealthy"], "fetch", mock_fetch):
            with pytest.raises(FetchError):
                fetchers.fetch_page("http://fail.example", "stealthy", max_retries=2)
        # max_retries=2 → 1 initial attempt + 2 retries = 3 total calls
        assert mock_fetch.call_count == 3

    @patch("time.sleep")
    def test_max_retries_zero_means_one_attempt(self, mock_sleep):
        import fetchers
        from fetchers import FetchError
        mock_fetch = MagicMock(side_effect=Exception("fail"))
        with patch.object(fetchers._FETCHER_MAP["stealthy"], "fetch", mock_fetch):
            with pytest.raises(FetchError):
                fetchers.fetch_page("http://fail.example", "stealthy", max_retries=0)
        assert mock_fetch.call_count == 1

    @patch("time.sleep")
    def test_fetch_error_message_includes_url(self, mock_sleep):
        import fetchers
        from fetchers import FetchError
        with patch.object(
            fetchers._FETCHER_MAP["stealthy"], "fetch",
            side_effect=Exception("refused"),
        ):
            with pytest.raises(FetchError, match="http://fail.example"):
                fetchers.fetch_page("http://fail.example", "stealthy", max_retries=0)

    @patch("time.sleep")
    def test_succeeds_on_second_attempt_after_first_failure(self, mock_sleep):
        import fetchers
        mock_page = MagicMock()
        mock_fetch = MagicMock(side_effect=[Exception("first fail"), mock_page])
        with patch.object(fetchers._FETCHER_MAP["stealthy"], "fetch", mock_fetch):
            result = fetchers.fetch_page("http://example.com", "stealthy", max_retries=1)
        assert result is mock_page
        assert mock_fetch.call_count == 2


# ══════════════════════════════════════════════════════════════════════════════
# fetch_page — proxy forwarding
# ══════════════════════════════════════════════════════════════════════════════

class TestFetchPageProxy:
    def test_proxy_rotator_passed_when_global_rotator_set(self):
        f = _reload_fetchers("http://p1.example:8080,http://p2.example:8080")
        mock_page = MagicMock()
        with patch.object(f._FETCHER_MAP["stealthy"], "fetch", return_value=mock_page) as mock_fetch:
            f.fetch_page("http://example.com", "stealthy", max_retries=0)
        kwargs = mock_fetch.call_args[1]
        assert "proxy_rotator" in kwargs
        assert kwargs["proxy_rotator"] is f.GLOBAL_ROTATOR

    def test_proxy_rotator_absent_when_no_proxies(self):
        f = _reload_fetchers("")
        mock_page = MagicMock()
        with patch.object(f._FETCHER_MAP["stealthy"], "fetch", return_value=mock_page) as mock_fetch:
            f.fetch_page("http://example.com", "stealthy", max_retries=0)
        kwargs = mock_fetch.call_args[1]
        assert "proxy_rotator" not in kwargs


# ══════════════════════════════════════════════════════════════════════════════
# fetch_page_async
# ══════════════════════════════════════════════════════════════════════════════

class TestFetchPageAsync:
    def setup_method(self):
        _reload_fetchers("")

    def test_async_version_delegates_to_sync(self):
        import fetchers
        mock_page = MagicMock()
        with patch("fetchers.fetch_page", return_value=mock_page) as mock_sync:
            result = asyncio.run(
                fetchers.fetch_page_async("http://example.com", "stealthy", max_retries=0)
            )
        assert result is mock_page
        mock_sync.assert_called_once_with(
            "http://example.com", "stealthy",
            delay_min=1.0, delay_max=3.0,
            max_retries=0, timeout=30, headless=True,
        )

    def test_async_passes_kwargs_through(self):
        import fetchers
        mock_page = MagicMock()
        with patch("fetchers.fetch_page", return_value=mock_page) as mock_sync:
            asyncio.run(
                fetchers.fetch_page_async(
                    "http://example.com", "dynamic",
                    delay_min=2.0, delay_max=5.0,
                    max_retries=1, timeout=60, headless=False,
                )
            )
        mock_sync.assert_called_once_with(
            "http://example.com", "dynamic",
            delay_min=2.0, delay_max=5.0,
            max_retries=1, timeout=60, headless=False,
        )
