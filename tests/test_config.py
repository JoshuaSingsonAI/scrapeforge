"""
tests/test_config.py — Unit tests for config.py

Tests:
  - Valid config loads correctly into ScrapeConfig
  - Invalid config raises ValueError
  - Missing required fields caught by schema
  - Composite fields (selectors list) parsed correctly
  - config_summary returns expected keys
"""

import json
import tempfile
from pathlib import Path

import pytest
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))
from config import load_config, config_summary, ScrapeConfig, ListingConfig, FieldSelector


# ── Fixtures ──────────────────────────────────────────────────────────────────

VALID_CONFIG = {
    "site_domain": "test.com",
    "version": "1.0",
    "fetcher": "stealthy",
    "listing_fetcher": "stealthy",
    "concurrency": 5,
    "delay_min": 1.0,
    "delay_max": 3.0,
    "max_retries": 3,
    "listing": {
        "item_link_selector": "a.product-link",
        "item_link_attribute": "href",
        "scroll_trigger": False,
        "max_pages": 100,
    },
    "detail": [
        {"field": "title",  "selector": "h1.title",     "attribute": "text"},
        {"field": "price",  "selector": "span.price",   "attribute": "text"},
        {"field": "images", "selector": "img.main-img", "attribute": "src", "multiple": True},
    ],
}

COMPOSITE_CONFIG = {
    **VALID_CONFIG,
    "detail": [
        {
            "field": "title_full",
            "selectors": ["h1.title", "p.subtitle"],
            "attribute": "text",
            "separator": " | ",
        }
    ],
}


def _write_tmp_config(data: dict) -> Path:
    """Write config JSON to a temp file and return its path."""
    f = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8")
    json.dump(data, f, indent=2)
    f.close()
    return Path(f.name)


# ── Tests: load_config ────────────────────────────────────────────────────────

class TestLoadConfig:
    def test_valid_config_returns_scrapeconfig(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        assert isinstance(cfg, ScrapeConfig)
        assert cfg.site_domain == "test.com"
        assert cfg.version == "1.0"
        assert cfg.concurrency == 5
        assert cfg.delay_min == 1.0
        assert cfg.delay_max == 3.0
        assert cfg.max_retries == 3
        path.unlink()

    def test_listing_config_parsed(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        assert isinstance(cfg.listing, ListingConfig)
        assert cfg.listing.item_link_selector == "a.product-link"
        assert cfg.listing.item_link_attribute == "href"
        assert cfg.listing.scroll_trigger is False
        assert cfg.listing.max_pages == 100
        path.unlink()

    def test_detail_fields_parsed(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        assert len(cfg.detail) == 3
        assert all(isinstance(f, FieldSelector) for f in cfg.detail)
        assert cfg.detail[0].field == "title"
        assert cfg.detail[2].multiple is True
        path.unlink()

    def test_detail_fields_name_list(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        assert cfg.detail_fields == ["title", "price", "images"]
        path.unlink()

    def test_composite_field_parsed(self):
        path = _write_tmp_config(COMPOSITE_CONFIG)
        cfg = load_config(path)
        f = cfg.detail[0]
        assert f.field == "title_full"
        assert f.is_composite is True
        assert f.selectors == ["h1.title", "p.subtitle"]
        assert f.separator == " | "
        path.unlink()

    def test_all_selectors_single(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        assert cfg.detail[0].all_selectors == ["h1.title"]
        path.unlink()

    def test_all_selectors_composite(self):
        path = _write_tmp_config(COMPOSITE_CONFIG)
        cfg = load_config(path)
        assert cfg.detail[0].all_selectors == ["h1.title", "p.subtitle"]
        path.unlink()

    def test_missing_required_field_raises(self):
        bad = {k: v for k, v in VALID_CONFIG.items() if k != "listing"}
        path = _write_tmp_config(bad)
        with pytest.raises(ValueError, match="Invalid selector config"):
            load_config(path)
        path.unlink()

    def test_empty_detail_raises(self):
        bad = {**VALID_CONFIG, "detail": []}
        path = _write_tmp_config(bad)
        with pytest.raises(ValueError):
            load_config(path)
        path.unlink()

    def test_field_without_selector_raises(self):
        bad = {
            **VALID_CONFIG,
            "detail": [{"field": "title"}],  # no selector or selectors
        }
        path = _write_tmp_config(bad)
        with pytest.raises(ValueError, match="must have either"):
            load_config(path)
        path.unlink()

    def test_file_not_found_raises(self):
        with pytest.raises(FileNotFoundError):
            load_config("/nonexistent/path/config.json")

    def test_invalid_fetcher_enum_raises(self):
        bad = {**VALID_CONFIG, "fetcher": "turbo"}  # not in ["static","stealthy","dynamic"]
        path = _write_tmp_config(bad)
        with pytest.raises(ValueError, match="Invalid selector config"):
            load_config(path)
        path.unlink()

    def test_defaults_applied(self):
        # Minimal config — should use defaults for optional fields
        minimal = {
            "site_domain": "minimal.com",
            "version": "1.0",
            "listing": {"item_link_selector": "a"},
            "detail": [{"field": "title", "selector": "h1", "attribute": "text"}],
        }
        path = _write_tmp_config(minimal)
        cfg = load_config(path)
        assert cfg.fetcher == "stealthy"
        assert cfg.listing_fetcher == "dynamic"
        assert cfg.concurrency == 5
        assert cfg.delay_min == 1.0
        assert cfg.delay_max == 3.0
        path.unlink()


# ── Tests: config_summary ─────────────────────────────────────────────────────

class TestConfigSummary:
    def test_summary_keys_present(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        summary = config_summary(cfg)
        required_keys = {"Domain", "Version", "Listing Fetcher", "Detail Fetcher",
                         "Scroll enabled", "Pagination", "Detail fields", "Concurrency", "Delay (s)"}
        assert required_keys.issubset(summary.keys())
        path.unlink()

    def test_summary_domain(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        assert config_summary(cfg)["Domain"] == "test.com"
        path.unlink()

    def test_summary_composite_count(self):
        path = _write_tmp_config(COMPOSITE_CONFIG)
        cfg = load_config(path)
        assert config_summary(cfg)["Composite fields"] == "1"
        path.unlink()

    def test_summary_no_pagination(self):
        path = _write_tmp_config(VALID_CONFIG)
        cfg = load_config(path)
        assert config_summary(cfg)["Pagination"] == "no"  # no next_page_selector set
        path.unlink()

    def test_summary_with_pagination(self):
        with_pag = {
            **VALID_CONFIG,
            "listing": {**VALID_CONFIG["listing"], "next_page_selector": "a.next"},
        }
        path = _write_tmp_config(with_pag)
        cfg = load_config(path)
        assert config_summary(cfg)["Pagination"] == "yes"
        path.unlink()
