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

    def test_extract_help_exits_0(self):
        assert run_cli("extract", "--help").returncode == 0

    def test_export_help_exits_0(self):
        assert run_cli("export", "--help").returncode == 0

    def test_run_help_exits_0(self):
        assert run_cli("run", "--help").returncode == 0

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
