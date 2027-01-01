"""
tests/test_cli.py — CLI integration smoke tests for ScrapeForge.

Runs each command as a real subprocess against cli.py.
No network access required — tests validate:
  - Exit codes are correct
  - Expected output keywords appear in stdout/stderr
  - --help outputs include expected flags
  - Commands fail gracefully with bad inputs
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
CLI  = [sys.executable, str(ROOT / "cli.py")]

# Env passed to all subprocesses:
# - PYTHONUTF8=1  → forces UTF-8 stdout/stderr, prevents cp1252 UnicodeEncodeError
# - NO_COLOR=1    → disables Rich colour + box-drawing characters in captured output
# - TERM=dumb     → additional hint for Rich to stay in plain mode
_SUBPROCESS_ENV = {**os.environ, "PYTHONUTF8": "1", "NO_COLOR": "1", "TERM": "dumb"}


def run_cli(*args, cwd=None) -> subprocess.CompletedProcess:
    """Run cli.py with the given args and return the CompletedProcess."""
    return subprocess.run(
        CLI + list(args),
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_SUBPROCESS_ENV,
    )


# ─────────────────────────────────────────────────────────────
# --help  (global + per-command)
# ─────────────────────────────────────────────────────────────

class TestHelp:
    def test_global_help_exits_0(self):
        r = run_cli("--help")
        assert r.returncode == 0

    def test_global_help_mentions_commands(self):
        r = run_cli("--help")
        combined = r.stdout + r.stderr
        for cmd in ("validate", "harvest", "extract", "export", "run", "jobs", "enrich", "download"):
            assert cmd in combined, f"'{cmd}' missing from --help"

    def test_validate_help_exits_0(self):
        assert run_cli("validate", "--help").returncode == 0

    def test_harvest_help_exits_0(self):
        assert run_cli("harvest", "--help").returncode == 0

    def test_harvest_help_has_dry_run_flag(self):
        r = run_cli("harvest", "--help")
        assert "--dry-run" in r.stdout + r.stderr

    def test_extract_help_exits_0(self):
        assert run_cli("extract", "--help").returncode == 0

    def test_export_help_exits_0(self):
        assert run_cli("export", "--help").returncode == 0

    def test_run_help_exits_0(self):
        assert run_cli("run", "--help").returncode == 0

    def test_run_help_has_dry_run_flag(self):
        r = run_cli("run", "--help")
        assert "--dry-run" in r.stdout + r.stderr

    def test_resume_help_exits_0(self):
        assert run_cli("resume", "--help").returncode == 0

    def test_status_help_exits_0(self):
        assert run_cli("status", "--help").returncode == 0

    def test_jobs_help_exits_0(self):
        assert run_cli("jobs", "--help").returncode == 0

    def test_download_help_exits_0(self):
        assert run_cli("download", "--help").returncode == 0

    def test_enrich_help_has_fields_flag(self):
        r = run_cli("enrich", "--help")
        assert "--fields" in r.stdout + r.stderr

    def test_enrich_help_has_model_flag(self):
        r = run_cli("enrich", "--help")
        assert "--model" in r.stdout + r.stderr

    def test_enrich_help_has_concurrency_flag(self):
        r = run_cli("enrich", "--help")
        assert "--concurrency" in r.stdout + r.stderr

    def test_download_help_has_img_col_flag(self):
        r = run_cli("download", "--help")
        assert "--img-col" in r.stdout + r.stderr

    def test_logs_help_exits_0(self):
        assert run_cli("logs", "--help").returncode == 0


# ─────────────────────────────────────────────────────────────
# validate
# ─────────────────────────────────────────────────────────────

class TestValidate:
    VALID_CONFIGS = [
        "configs/1stdibs.json",
        "configs/ebay.json",
        "configs/shopify_generic.json",
        "configs/chairish.json",
        "configs/woocommerce_generic.json",
        "configs/bigcommerce_generic.json",
    ]

    @pytest.mark.parametrize("config", VALID_CONFIGS)
    def test_valid_config_exits_0(self, config):
        r = run_cli("validate", config)
        assert r.returncode == 0, f"validate {config} failed:\n{r.stderr}"

    @pytest.mark.parametrize("config", VALID_CONFIGS)
    def test_valid_config_prints_domain(self, config):
        r = run_cli("validate", config)
        combined = r.stdout + r.stderr
        # Every valid config should output some domain info
        assert len(combined.strip()) > 0

    def test_missing_config_file_exits_nonzero(self, tmp_path):
        r = run_cli("validate", str(tmp_path / "nonexistent.json"))
        assert r.returncode != 0

    def test_invalid_config_json_exits_nonzero(self, tmp_path):
        """A JSON file that fails schema validation should exit 1."""
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({"site_domain": "test.com"}), encoding="utf-8")
        r = run_cli("validate", str(bad))
        assert r.returncode != 0

    def test_unparseable_json_exits_nonzero(self, tmp_path):
        """A file that isn't valid JSON should cause a non-zero exit."""
        bad = tmp_path / "broken.json"
        bad.write_text("this is not json {{{{", encoding="utf-8")
        r = run_cli("validate", str(bad))
        assert r.returncode != 0

    def test_valid_config_output_contains_field_info(self):
        """validate should print detail about the config (fetcher, fields, etc.)"""
        r = run_cli("validate", "configs/ebay.json")
        combined = r.stdout + r.stderr
        # Should mention something about domain or fetcher
        assert any(word in combined.lower() for word in ("domain", "ebay", "fetcher", "field"))


# ─────────────────────────────────────────────────────────────
# jobs  (uses a temp DB to avoid polluting real data)
# ─────────────────────────────────────────────────────────────

class TestJobs:
    def test_jobs_exits_0_with_empty_db(self, tmp_path):
        db = tmp_path / "test.db"
        r = run_cli("jobs", "--db", str(db))
        assert r.returncode == 0

    def test_jobs_empty_db_prints_no_jobs(self, tmp_path):
        db = tmp_path / "test.db"
        r = run_cli("jobs", "--db", str(db))
        combined = r.stdout + r.stderr
        assert "no jobs" in combined.lower()

    def test_jobs_shows_created_job(self, tmp_path):
        """Create a job via DB then verify jobs command shows it."""
        import sys
        sys.path.insert(0, str(ROOT))
        from db import init_db, create_job
        db = tmp_path / "test.db"
        init_db(db)
        create_job("https://example.com/shop", "configs/ebay.json", str(tmp_path), db)

        r = run_cli("jobs", "--db", str(db))
        assert r.returncode == 0
        combined = r.stdout + r.stderr
        assert "example.com" in combined


# ─────────────────────────────────────────────────────────────
# status  (requires a known job)
# ─────────────────────────────────────────────────────────────

class TestStatus:
    def test_status_unknown_job_exits_nonzero(self, tmp_path):
        db = tmp_path / "test.db"
        r = run_cli("status", "nonexistent-job-id", "--db", str(db))
        assert r.returncode != 0

    def test_status_known_job_exits_0(self, tmp_path):
        import sys
        sys.path.insert(0, str(ROOT))
        from db import init_db, create_job
        db = tmp_path / "test.db"
        init_db(db)
        job_id = create_job("https://example.com", "configs/ebay.json", str(tmp_path), db)

        r = run_cli("status", job_id, "--db", str(db))
        assert r.returncode == 0

    def test_status_output_contains_job_id(self, tmp_path):
        import sys
        sys.path.insert(0, str(ROOT))
        from db import init_db, create_job
        db = tmp_path / "test.db"
        init_db(db)
        job_id = create_job("https://example.com", "configs/ebay.json", str(tmp_path), db)

        r = run_cli("status", job_id, "--db", str(db))
        combined = r.stdout + r.stderr
        # Should show at least some part of the job ID
        assert job_id[:8] in combined


# ─────────────────────────────────────────────────────────────
# download  (no actual HTTP — tests arg validation only)
# ─────────────────────────────────────────────────────────────

class TestDownload:
    def test_nonexistent_csv_exits_nonzero(self, tmp_path):
        r = run_cli("download", str(tmp_path / "missing.csv"))
        assert r.returncode != 0

    def test_missing_csv_prints_error_message(self, tmp_path):
        r = run_cli("download", str(tmp_path / "missing.csv"))
        combined = r.stdout + r.stderr
        assert len(combined.strip()) > 0  # Should print something

    def test_empty_csv_no_images_exits_ok(self, tmp_path):
        """A CSV with no image URLs should complete without crash (0 images)."""
        csv = tmp_path / "results.csv"
        csv.write_text("_url,title\nhttps://example.com/1,Widget\n", encoding="utf-8")
        out = tmp_path / "downloads"
        r = run_cli(
            "download", str(csv),
            "--img-col", "image_urls",  # column doesn't exist in the CSV
            "--out-dir", str(out),
        )
        # Should not crash — just report 0 images
        assert r.returncode == 0

    def test_download_help_shows_out_dir_flag(self):
        r = run_cli("download", "--help")
        combined = r.stdout + r.stderr
        assert "--out-dir" in combined


# ─────────────────────────────────────────────────────────────
# logs  (reads log files — may not exist in CI, should handle gracefully)
# ─────────────────────────────────────────────────────────────

class TestLogs:
    def test_logs_exits_0_even_without_log_file(self):
        """logs command should not crash if log files don't exist yet."""
        r = run_cli("logs")
        assert r.returncode == 0

    def test_logs_events_exits_0(self):
        """--events may print real data; must not crash (exit code 0 or 1 from content not crash)."""
        r = run_cli("logs", "--events")
        # A UnicodeEncodeError would produce a non-zero exit with a traceback in stderr
        assert "UnicodeEncodeError" not in r.stderr
        assert "Traceback" not in r.stderr

    def test_logs_errors_exits_0(self):
        """--errors flag reads error log; must not crash."""
        r = run_cli("logs", "--errors")
        assert "UnicodeEncodeError" not in r.stderr
        assert "Traceback" not in r.stderr

    def test_logs_n_flag_accepted(self):
        r = run_cli("logs", "-n", "10")
        assert r.returncode == 0


# ─────────────────────────────────────────────────────────────
# run  (full pipeline execution)
# ─────────────────────────────────────────────────────────────

class TestRun:
    def test_run_accepts_rate_limit_flags(self, tmp_path):
        """Verify the run command accepts the new override flags."""
        db = tmp_path / "test.db"
        
        # We expect this to fail because we pass a fake URL, but it should fail 
        # normally inside the python code (exit code 1, "Failed to fetch"), 
        # meaning Typer successfully parsed the arguments.
        r = run_cli(
            "run", "configs/ebay.json",
            "--url", "http://fake.example.com/shop",
            "--delay-min", "0.5",
            "--delay-max", "1.5",
            "--concurrency", "10",
            "--db", str(db)
        )
        
        # Typer exit code for bad flags is usually 2. 
        # We expect 1 (Fetch failed) or to see our rate limit log print.
        assert r.returncode != 2
        
        combined = r.stdout + r.stderr
        # Check that the CLI correctly parsed and echoed the limits
        assert "0.5" in combined
        assert "1.5" in combined
        assert "10" in combined


# ─────────────────────────────────────────────────────────────
# --dry-run  (single-URL selector test, mocked network)
# ─────────────────────────────────────────────────────────────

class TestDryRun:
    @staticmethod
    def _write_sample_config(tmp_path: Path) -> Path:
        cfg_data = {
            "site_domain": "example.com",
            "version": "1.0",
            "fetcher": "static",
            "listing_fetcher": "static",
            "listing": {
                "item_link_selector": "a.product",
                "item_link_attribute": "href",
                "next_page_selector": "a.next",
                "next_page_attribute": "href",
                "scroll_trigger": True,
                "scroll_max_pages": 50,
            },
            "detail": [
                {"field": "title", "selector": "h1.title", "attribute": "text"},
                {"field": "price", "selector": "span.price", "attribute": "text"},
            ],
        }
        cfg_path = tmp_path / "sample_config.json"
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        return cfg_path

    @staticmethod
    def _make_fake_page(css_map: dict):
        from unittest.mock import MagicMock

        page = MagicMock()
        page.css.side_effect = lambda sel: css_map.get(sel, [])
        return page

    @staticmethod
    def _make_el(text: str = "", attrib: dict | None = None):
        from unittest.mock import MagicMock

        el = MagicMock()
        el.text = text
        el.attrib = attrib or {}
        return el

    def test_run_dry_run_listing_and_single_sample_item(self, tmp_path, monkeypatch):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod

        cfg_path = self._write_sample_config(tmp_path)
        db_path = tmp_path / "should_not_exist.db"

        listing_page = self._make_fake_page({
            "a.product": [
                self._make_el(attrib={"href": "https://example.com/item/1"}),
                self._make_el(attrib={"href": "https://example.com/item/2"}),
            ],
            "a.next": [self._make_el(attrib={"href": "https://example.com/shop?page=2"})],
        })
        detail_page = self._make_fake_page({
            "h1.title": [self._make_el(text="Vintage Lamp")],
            "span.price": [self._make_el(text="$250")],
        })

        fetched_urls = []

        def fake_fetch(url, fetcher_name="stealthy", **kwargs):
            fetched_urls.append((url, fetcher_name, kwargs.get("max_retries")))
            if url == "https://example.com/shop":
                return listing_page
            return detail_page

        monkeypatch.setattr(cli_mod, "fetch_page", fake_fetch)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            ["run", str(cfg_path), "--url", "https://example.com/shop", "--dry-run", "--db", str(db_path)],
        )

        assert result.exit_code == 0, result.output
        assert not db_path.exists()
        # Only the listing URL + first sample item URL should be fetched (no pagination/item #2)
        assert fetched_urls == [
            ("https://example.com/shop", "static", 0),
            ("https://example.com/item/1", "static", 0),
        ]
        assert "Vintage Lamp" in result.output
        assert "$250" in result.output
        assert "2/2 detail fields extracted" in result.output

    def test_run_dry_run_falls_back_to_input_url_when_no_listing_links(self, tmp_path, monkeypatch):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod

        cfg_path = self._write_sample_config(tmp_path)
        db_path = tmp_path / "should_not_exist.db"

        single_item_page = self._make_fake_page({
            "a.product": [],
            "a.next": [],
            "h1.title": [self._make_el(text="Direct Item")],
            "span.price": [self._make_el(text="$99")],
        })

        fetched_urls = []

        def fake_fetch(url, fetcher_name="stealthy", **kwargs):
            fetched_urls.append(url)
            return single_item_page

        monkeypatch.setattr(cli_mod, "fetch_page", fake_fetch)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            ["run", str(cfg_path), "--url", "https://example.com/item/99", "--dry-run", "--db", str(db_path)],
        )

        assert result.exit_code == 0, result.output
        assert not db_path.exists()
        assert fetched_urls == ["https://example.com/item/99"]
        assert "Direct Item" in result.output
        assert "$99" in result.output

    def test_harvest_dry_run_tests_listing_only_without_db_writes(self, tmp_path, monkeypatch):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod

        cfg_path = self._write_sample_config(tmp_path)
        db_path = tmp_path / "should_not_exist.db"

        listing_page = self._make_fake_page({
            "a.product": [
                self._make_el(attrib={"href": "https://example.com/item/1"}),
                self._make_el(attrib={"href": "https://example.com/item/2"}),
            ],
            "a.next": [self._make_el(attrib={"href": "https://example.com/shop?page=2"})],
        })

        fetched_urls = []

        def fake_fetch(url, fetcher_name="stealthy", **kwargs):
            fetched_urls.append(url)
            return listing_page

        monkeypatch.setattr(cli_mod, "fetch_page", fake_fetch)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            ["harvest", str(cfg_path), "--url", "https://example.com/shop", "--dry-run", "--db", str(db_path)],
        )

        assert result.exit_code == 0, result.output
        assert not db_path.exists()
        assert fetched_urls == ["https://example.com/shop"]
        assert "2 item link(s) matched" in result.output

    def test_dry_run_fetch_error_exits_1(self, tmp_path, monkeypatch):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod
        from fetchers import FetchError

        cfg_path = self._write_sample_config(tmp_path)
        db_path = tmp_path / "should_not_exist.db"

        def failing_fetch(*args, **kwargs):
            raise FetchError("connection refused")

        monkeypatch.setattr(cli_mod, "fetch_page", failing_fetch)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            ["run", str(cfg_path), "--url", "https://example.com/shop", "--dry-run", "--db", str(db_path)],
        )

        assert result.exit_code == 1
        assert not db_path.exists()
        assert "Dry-run fetch failed" in result.output

    def test_run_dry_run_applies_delay_overrides_and_clamps_delay_max(self, tmp_path, monkeypatch):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod

        cfg_path = self._write_sample_config(tmp_path)
        db_path = tmp_path / "should_not_exist.db"
        captured_calls = []

        single_page = self._make_fake_page({
            "a.product": [],
            "h1.title": [self._make_el(text="Lamp")],
            "span.price": [self._make_el(text="$50")],
        })

        def fake_fetch(url, fetcher_name="stealthy", **kwargs):
            captured_calls.append((url, fetcher_name, kwargs.get("delay_min"), kwargs.get("delay_max")))
            return single_page

        monkeypatch.setattr(cli_mod, "fetch_page", fake_fetch)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            [
                "run",
                str(cfg_path),
                "--url",
                "https://example.com/item/1",
                "--delay-min",
                "2.5",
                "--delay-max",
                "1.0",
                "--concurrency",
                "0",
                "--dry-run",
                "--db",
                str(db_path),
            ],
        )

        assert result.exit_code == 0, result.output
        assert not db_path.exists()
        assert captured_calls == [("https://example.com/item/1", "static", 2.5, 2.5)]

    def test_run_dry_run_detail_fetch_error_exits_1(self, tmp_path, monkeypatch):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod
        from fetchers import FetchError

        cfg_path = self._write_sample_config(tmp_path)
        db_path = tmp_path / "should_not_exist.db"

        listing_page = self._make_fake_page({
            "a.product": [self._make_el(attrib={"href": "https://example.com/item/1"})],
            "a.next": [],
        })

        def fake_fetch(url, fetcher_name="stealthy", **kwargs):
            if url == "https://example.com/shop":
                return listing_page
            raise FetchError("detail page 403")

        monkeypatch.setattr(cli_mod, "fetch_page", fake_fetch)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            ["run", str(cfg_path), "--url", "https://example.com/shop", "--dry-run", "--db", str(db_path)],
        )

        assert result.exit_code == 1
        assert not db_path.exists()
        assert "Dry-run fetch failed: detail page 403" in result.output

    def test_dry_run_value_error_exits_1(self, tmp_path, monkeypatch):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod

        cfg_path = self._write_sample_config(tmp_path)

        def bad_fetcher(*args, **kwargs):
            raise ValueError("Unknown fetcher 'invalid'")

        monkeypatch.setattr(cli_mod, "fetch_page", bad_fetcher)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            ["harvest", str(cfg_path), "--url", "https://example.com/shop", "--dry-run"],
        )

        assert result.exit_code == 1
        assert "Dry-run fetch failed: Unknown fetcher 'invalid'" in result.output

    @pytest.mark.parametrize("subcommand", ["run", "harvest"])
    def test_dry_run_missing_config_exits_1_without_fetching(self, tmp_path, monkeypatch, subcommand):
        from typer.testing import CliRunner

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod

        called = False

        def unexpected_fetch(*args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("fetch_page should not be called when config fails to load")

        monkeypatch.setattr(cli_mod, "fetch_page", unexpected_fetch)

        runner = CliRunner()
        result = runner.invoke(
            cli_mod.app,
            [subcommand, str(tmp_path / "missing.json"), "--url", "https://example.com/shop", "--dry-run"],
        )

        assert result.exit_code == 1
        assert not called
        assert "Config error" in result.output


class TestDryRunSelectors:
    def test_count_field_matches_single_and_composite(self):
        sys.path.insert(0, str(ROOT))
        import cli as cli_mod
        from config import FieldSelector

        page = TestDryRun._make_fake_page({
            "h1.title": [TestDryRun._make_el("A"), TestDryRun._make_el("B"), TestDryRun._make_el("C")],
            "p.subtitle": [TestDryRun._make_el("Sub")],
        })

        single = FieldSelector(field="title", selector="h1.title", attribute="text")
        composite = FieldSelector(field="full_title", selectors=["h1.title", "p.subtitle"], attribute="text")
        missing = FieldSelector(field="sku", selector="span.sku", attribute="text")

        assert cli_mod._count_field_matches(page, single) == 3
        assert cli_mod._count_field_matches(page, composite) == 4
        assert cli_mod._count_field_matches(page, missing) == 0

    def test_count_field_matches_skips_selector_errors(self):
        from unittest.mock import MagicMock

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod
        from config import FieldSelector

        page = MagicMock()

        def css_side_effect(sel):
            if sel == "bad[[[":
                raise RuntimeError("invalid CSS selector")
            return [TestDryRun._make_el("Ok1"), TestDryRun._make_el("Ok2")]

        page.css.side_effect = css_side_effect
        composite = FieldSelector(field="mixed", selectors=["bad[[[", "span.good"], attribute="text")

        assert cli_mod._count_field_matches(page, composite) == 2

    def test_dry_run_selectors_deduplicates_and_caps_sample_links(self, monkeypatch):
        sys.path.insert(0, str(ROOT))
        import cli as cli_mod
        from config import FieldSelector, ListingConfig, ScrapeConfig

        raw_hrefs = [
            "https://example.com/item/1",
            "https://example.com/item/2",
            "https://example.com/item/1",  # duplicate should be collapsed
            "/item/3",
            "/item/4",
            "/item/5",
            "/item/6",
        ]
        listing_page = TestDryRun._make_fake_page({
            "a.product": [TestDryRun._make_el(attrib={"href": href}) for href in raw_hrefs],
            "a.next": [],
        })
        monkeypatch.setattr(cli_mod, "fetch_page", lambda *args, **kwargs: listing_page)

        cfg = ScrapeConfig(
            site_domain="example.com",
            version="1.0",
            fetcher="stealthy",
            listing_fetcher="dynamic",
            listing=ListingConfig(item_link_selector="a.product", next_page_selector=None),
            detail=[FieldSelector(field="title", selector="h1.title")],
        )

        report = cli_mod.dry_run_selectors("https://example.com/shop", cfg, include_detail=False)

        assert report["listing"]["match_count"] == 6
        assert report["listing"]["sample_links"] == [
            "https://example.com/item/1",
            "https://example.com/item/2",
            "https://example.com/item/3",
            "https://example.com/item/4",
            "https://example.com/item/5",
        ]
        assert report["listing"]["next_page_selector"] is None
        assert report["listing"]["next_page_url"] is None
        assert report["detail_url"] is None
        assert report["detail_source"] is None
        assert report["detail"] == []

    def test_dry_run_selectors_uses_distinct_fetchers_and_reports_composite_and_multiple_fields(self, monkeypatch):
        sys.path.insert(0, str(ROOT))
        import cli as cli_mod
        from config import FieldSelector, ListingConfig, ScrapeConfig

        listing_page = TestDryRun._make_fake_page({
            "a.product": [TestDryRun._make_el(attrib={"href": "https://example.com/item/10"})],
            "a.next": [TestDryRun._make_el(attrib={"href": "/shop?page=2"})],
        })
        detail_page = TestDryRun._make_fake_page({
            "h1.title": [TestDryRun._make_el(text="Oak Chair")],
            "p.subtitle": [TestDryRun._make_el(text="Mid-Century")],
            "img.gallery": [
                TestDryRun._make_el(attrib={"src": "https://cdn.example.com/1.jpg"}),
                TestDryRun._make_el(attrib={"src": "https://cdn.example.com/2.jpg"}),
            ],
        })

        fetch_calls = []

        def fake_fetch(url, fetcher_name="stealthy", **kwargs):
            fetch_calls.append((url, fetcher_name, kwargs.get("delay_min"), kwargs.get("delay_max"), kwargs.get("max_retries")))
            return listing_page if url == "https://example.com/shop" else detail_page

        monkeypatch.setattr(cli_mod, "fetch_page", fake_fetch)

        cfg = ScrapeConfig(
            site_domain="example.com",
            version="1.0",
            fetcher="stealthy",
            listing_fetcher="dynamic",
            delay_min=0.25,
            delay_max=0.75,
            listing=ListingConfig(item_link_selector="a.product", next_page_selector="a.next"),
            detail=[
                FieldSelector(
                    field="full_title",
                    selectors=["h1.title", "p.subtitle"],
                    attribute="text",
                    separator=" - ",
                ),
                FieldSelector(
                    field="images",
                    selector="img.gallery",
                    attribute="src",
                    multiple=True,
                    separator=";",
                ),
                FieldSelector(field="missing", selector="span.none", attribute="text"),
            ],
        )

        report = cli_mod.dry_run_selectors("https://example.com/shop", cfg, include_detail=True)

        assert fetch_calls == [
            ("https://example.com/shop", "dynamic", 0.25, 0.75, 0),
            ("https://example.com/item/10", "stealthy", 0.25, 0.75, 0),
        ]
        assert report["listing"]["next_page_url"] == "https://example.com/shop?page=2"
        assert report["detail_url"] == "https://example.com/item/10"
        assert report["detail_source"] == "sample_item"
        assert report["detail"] == [
            {
                "field": "full_title",
                "selectors": ["h1.title", "p.subtitle"],
                "attribute": "text",
                "match_count": 2,
                "value": "Oak Chair - Mid-Century",
            },
            {
                "field": "images",
                "selectors": ["img.gallery"],
                "attribute": "src",
                "match_count": 2,
                "value": "https://cdn.example.com/1.jpg;https://cdn.example.com/2.jpg",
            },
            {
                "field": "missing",
                "selectors": ["span.none"],
                "attribute": "text",
                "match_count": 0,
                "value": "",
            },
        ]


class TestDryRunReportRendering:
    @staticmethod
    def _capture_render(monkeypatch, report: dict) -> str:
        import io
        from rich.console import Console

        sys.path.insert(0, str(ROOT))
        import cli as cli_mod

        buf = io.StringIO()
        test_console = Console(file=buf, force_terminal=False, no_color=True, width=220)
        monkeypatch.setattr(cli_mod, "console", test_console)
        cli_mod._render_dry_run_report(report)
        return buf.getvalue()

    def test_render_listing_only_zero_matches_and_unmatched_next_page(self, monkeypatch):
        output = self._capture_render(monkeypatch, {
            "url": "https://example.com/empty",
            "domain": "example.com",
            "listing": {
                "item_link_selector": "a.product",
                "match_count": 0,
                "sample_links": [],
                "next_page_selector": "a.next",
                "next_page_url": None,
            },
            "detail_url": None,
            "detail_source": None,
            "detail": [],
        })

        assert "Dry Run - example.com" in output
        assert "a.product" in output
        assert "a.next" in output
        assert "(none)" in output
        assert "0 item link(s) matched." in output
        assert "Detail Selectors" not in output

    def test_render_listing_limits_sample_preview_to_three_links(self, monkeypatch):
        samples = [f"https://example.com/item/{i}" for i in range(1, 6)]
        output = self._capture_render(monkeypatch, {
            "url": "https://example.com/shop",
            "domain": "example.com",
            "listing": {
                "item_link_selector": "a.product",
                "match_count": 5,
                "sample_links": samples,
                "next_page_selector": None,
                "next_page_url": None,
            },
            "detail_url": None,
            "detail_source": None,
            "detail": [],
        })

        assert "https://example.com/item/1" in output
        assert "https://example.com/item/2" in output
        assert "https://example.com/item/3" in output
        assert "https://example.com/item/4" not in output
        assert "https://example.com/item/5" not in output
        assert "5 item link(s) matched." in output

    def test_render_detail_truncates_long_value_and_counts_matched_fields(self, monkeypatch):
        long_title = "X" * 95
        output = self._capture_render(monkeypatch, {
            "url": "https://example.com/shop",
            "domain": "example.com",
            "listing": {
                "item_link_selector": "a.product",
                "match_count": 1,
                "sample_links": ["https://example.com/item/1"],
                "next_page_selector": "a.next",
                "next_page_url": "https://example.com/shop?page=2",
            },
            "detail_url": "https://example.com/item/1",
            "detail_source": "sample_item",
            "detail": [
                {
                    "field": "title",
                    "selectors": ["h1.title"],
                    "attribute": "text",
                    "match_count": 1,
                    "value": long_title,
                },
                {
                    "field": "price",
                    "selectors": ["span.price"],
                    "attribute": "text",
                    "match_count": 0,
                    "value": "",
                },
            ],
        })

        assert "(first harvested link)" in output
        assert ("X" * 77) + "..." in output
        assert "X" * 78 not in output
        assert "(empty)" in output
        assert "1/2 detail fields extracted." in output

    def test_render_detail_input_url_fallback_note(self, monkeypatch):
        output = self._capture_render(monkeypatch, {
            "url": "https://example.com/item/direct",
            "domain": "example.com",
            "listing": {
                "item_link_selector": "a.product",
                "match_count": 0,
                "sample_links": [],
                "next_page_selector": None,
                "next_page_url": None,
            },
            "detail_url": "https://example.com/item/direct",
            "detail_source": "input_url_fallback",
            "detail": [
                {
                    "field": "title",
                    "selectors": ["h1.title"],
                    "attribute": "text",
                    "match_count": 1,
                    "value": "Direct Product",
                },
            ],
        })

        assert "(input URL (0 listing links matched))" in output
        assert "Direct Product" in output
        assert "1/1 detail fields extracted." in output
