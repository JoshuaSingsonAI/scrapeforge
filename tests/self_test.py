"""
tests/self_test.py — Comprehensive self-test for ScrapeForge.
Run with: python tests/self_test.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path

# Make sure we can import from project root
sys.path.insert(0, str(Path(__file__).parent.parent))


def main():
    PASS = "  ✓ PASS"
    FAIL = "  ✗ FAIL"
    results = []

    def check(name: str, condition: bool, detail: str = ""):
        results.append((name, condition, detail))
        icon = PASS if condition else FAIL
        suffix = f"  ({detail})" if detail and not condition else ""
        print(f"{icon}  {name}{suffix}")

    # ─────────────────────────────────────────────────────────────
    # 1. Syntax – all Python files compile
    # ─────────────────────────────────────────────────────────────
    print("\n── Syntax Checks ───────────────────────────────────────")
    files = [
        "cli.py", "ui.py", "ai_enricher.py", "db.py",
        "config.py", "logger.py", "harvester.py",
        "extractor.py", "exporter.py", "fetchers.py",
    ]
    for f in files:
        r = subprocess.run(
            [sys.executable, "-m", "py_compile", f],
            cwd=str(Path(__file__).parent.parent),
            capture_output=True, text=True,
        )
        check(f"syntax: {f}", r.returncode == 0, r.stderr.strip()[:80])

    # ─────────────────────────────────────────────────────────────
    # 2. Module imports
    # ─────────────────────────────────────────────────────────────
    print("\n── Import Checks ───────────────────────────────────────")
    for mod in ["db", "config", "logger", "ai_enricher"]:
        try:
            __import__(mod)
            check(f"import {mod}", True)
        except Exception as e:
            check(f"import {mod}", False, str(e)[:80])

    # ─────────────────────────────────────────────────────────────
    # 3. Config module — load real configs
    # ─────────────────────────────────────────────────────────────
    print("\n── Config Module ───────────────────────────────────────")
    from config import load_config, config_summary

    configs_dir = Path(__file__).parent.parent / "configs"
    for cfg_path in sorted(configs_dir.glob("*.json")):
        try:
            cfg = load_config(cfg_path)
            summary = config_summary(cfg)
            check(
                f"load {cfg_path.name}",
                bool(cfg.site_domain) and len(cfg.detail) >= 1 and len(summary) >= 5,
            )
        except Exception as e:
            check(f"load {cfg_path.name}", False, str(e)[:80])

    # Invalid config rejected
    import json
    bad = {"site_domain": "x.com"}  # missing required fields
    tmp_cfg = Path(tempfile.mkdtemp()) / "bad.json"
    tmp_cfg.write_text(json.dumps(bad))
    try:
        load_config(tmp_cfg)
        check("invalid config rejected", False, "should have raised ValueError")
    except ValueError:
        check("invalid config rejected", True)
    except Exception as e:
        check("invalid config rejected", False, str(e)[:60])
    tmp_cfg.unlink()

    # ─────────────────────────────────────────────────────────────
    # 4. Database module
    # ─────────────────────────────────────────────────────────────
    print("\n── Database Module ─────────────────────────────────────")
    from db import (
        init_db, create_job, get_job, set_job_status, list_jobs,
        insert_links, get_pending_links, mark_link_done, mark_link_failed,
        count_links, save_result, get_all_results, JobStatus, LinkStatus,
    )

    tmp_db = Path(tempfile.mkdtemp()) / "test.db"
    init_db(tmp_db)
    check("init_db creates file", tmp_db.exists())

    job_id = create_job("https://test.com", "cfg.json", "out/", tmp_db)
    check("create_job returns uuid", len(job_id) == 36)

    row = dict(get_job(job_id, tmp_db))
    check("get_job finds job", row["status"] == "PENDING")

    set_job_status(job_id, JobStatus.RUNNING, tmp_db)
    check("set_job_status RUNNING", dict(get_job(job_id, tmp_db))["status"] == "RUNNING")

    urls = [f"https://test.com/{i}" for i in range(10)]
    total = insert_links(job_id, urls, tmp_db)
    check("insert_links returns total", total == 10)

    insert_links(job_id, urls[:3], tmp_db)  # duplicates — total stays 10
    c = count_links(job_id, tmp_db)
    check("duplicate links ignored", c["total"] == 10)

    pending = get_pending_links(job_id, batch=5, db_path=tmp_db)
    check("get_pending_links batch=5", len(pending) == 5)

    lid = pending[0]["id"]
    mark_link_done(lid, tmp_db)
    mark_link_failed(pending[1]["id"], "404", tmp_db)
    c2 = count_links(job_id, tmp_db)
    check("mark_link_done counted", c2["done"] == 1)
    check("mark_link_failed counted", c2["failed"] == 1)

    save_result(lid, json.dumps({"title": "Widget", "price": "$10"}), tmp_db)
    res = get_all_results(job_id, tmp_db)
    check("save_result + get_all_results", len(res) == 1 and "Widget" in res[0]["raw_json"])

    all_jobs = list_jobs(tmp_db)
    check("list_jobs returns rows", len(all_jobs) >= 1)

    # ─────────────────────────────────────────────────────────────
    # 5. AI Enricher — offline graceful degradation
    # ─────────────────────────────────────────────────────────────
    print("\n── AI Enricher (offline mode) ──────────────────────────")
    from ai_enricher import ollama_is_running, ollama_list_models, enrich_records_sync

    ollama_up = ollama_is_running()
    check("ollama_is_running callable", True)  # just calling it should not crash
    check(f"ollama_is_running = {ollama_up}", True)  # always passes — informational

    if not ollama_up:
        # Offline: should return records unchanged
        recs = [{"title": "Test item", "price": "$50", "category": "", "material": ""}]
        result = enrich_records_sync(recs, ["category", "material"])
        check("graceful degrade (offline)", result == recs)
    else:
        # Online: test with real model
        models = ollama_list_models()
        check(f"models available: {models[:2]}", len(models) > 0)

        recs = [
            {
                "title": "Antique Oak Writing Desk, Victorian circa 1880",
                "price": "$1,200",
                "description": "Beautiful writing desk with leather top and brass fittings.",
                "category": "", "material": "", "period": "", "condition": "",
            }
        ]
        result = enrich_records_sync(
            recs, ["category", "material", "period", "condition"],
            concurrency=1,
            context="antique furniture auction listings",
        )
        filled_any = any(result[0].get(f) for f in ["category", "material", "period", "condition"])
        check("ollama enriched at least 1 field", filled_any)
        for f in ["category", "material", "period", "condition"]:
            val = result[0].get(f, "")
            if val:
                print(f"       → {f}: {val}")

    # ─────────────────────────────────────────────────────────────
    # 6. CLI commands (smoke test, no actual scraping)
    # ─────────────────────────────────────────────────────────────
    print("\n── CLI Smoke Tests ─────────────────────────────────────")
    root = str(Path(__file__).parent.parent)

    # validate command — valid config
    r = subprocess.run(
        [sys.executable, "cli.py", "validate", "configs/shopify_generic.json"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    check("cli validate (valid config) exit 0", r.returncode == 0,
          r.stderr.strip()[:60] if r.returncode != 0 else "")

    # validate command — bad config
    bad_cfg = Path(root) / "_bad_test.json"
    bad_cfg.write_text(json.dumps({"x": 1}))
    r2 = subprocess.run(
        [sys.executable, "cli.py", "validate", str(bad_cfg)],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    bad_cfg.unlink(missing_ok=True)
    check("cli validate (invalid config) exit 1", r2.returncode == 1)

    # jobs command — no crash
    r3 = subprocess.run(
        [sys.executable, "cli.py", "jobs"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    check("cli jobs runs without crash", r3.returncode == 0,
          r3.stderr.strip()[:60] if r3.returncode != 0 else "")

    # enrich --help registered
    r4 = subprocess.run(
        [sys.executable, "cli.py", "enrich", "--help"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    # Typer exits 0 on --help
    check("cli enrich --help has --fields", "--fields" in r4.stdout)
    check("cli enrich --help has --model",  "--model"  in r4.stdout)

    # ─────────────────────────────────────────────────────────────
    # Summary
    # ─────────────────────────────────────────────────────────────
    passed = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    total  = len(results)

    print()
    print("=" * 50)
    print(f"  SELF-TEST COMPLETE: {passed}/{total} passed", end="")
    if failed:
        print(f"  ← {failed} FAILED")
        print()
        print("  Failures:")
        for name, ok, detail in results:
            if not ok:
                print(f"    ✗ {name}: {detail}")
    else:
        print("  ✓ ALL PASS")
    print("=" * 50)
    print()

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
