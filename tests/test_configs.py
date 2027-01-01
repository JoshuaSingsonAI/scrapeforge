"""
tests/test_configs.py — Schema validation for all configs/*.json files.

Ensures every config shipped with ScrapeForge:
  1. Is valid JSON
  2. Passes the selector_schema.json JSON Schema
  3. Can be successfully loaded by load_config() into a ScrapeConfig
  4. Has at least one detail field declared
  5. Has a non-empty site_domain

This test acts as a CI gate — any new config added to configs/ is
automatically included in the test run.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import jsonschema
from config import load_config, config_summary, ScrapeConfig

ROOT        = Path(__file__).parent.parent
CONFIGS_DIR = ROOT / "configs"
SCHEMA_PATH = ROOT / "selector_schema.json"

# ─── collect all JSON files in configs/ dynamically ──────────────────────────
config_files = sorted(CONFIGS_DIR.glob("*.json"))

# Parameterise every test over every config file so failures are per-file
@pytest.fixture(scope="module")
def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


# ─────────────────────────────────────────────────────────────
# Sanity: schema file and configs directory exist
# ─────────────────────────────────────────────────────────────

class TestInfrastructure:
    def test_schema_file_exists(self):
        assert SCHEMA_PATH.exists(), f"selector_schema.json not found at {SCHEMA_PATH}"

    def test_schema_is_valid_json(self):
        data = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        assert isinstance(data, dict)

    def test_configs_dir_exists(self):
        assert CONFIGS_DIR.exists(), f"configs/ directory not found at {CONFIGS_DIR}"

    def test_at_least_one_config_exists(self):
        assert len(config_files) > 0, "No .json files found in configs/"

    def test_known_configs_present(self):
        """The bundled configs should always exist."""
        names = {f.name for f in config_files}
        for expected in (
            "ebay.json",
            "shopify_generic.json",
            "1stdibs.json",
            "woocommerce_generic.json",
            "bigcommerce_generic.json",
        ):
            assert expected in names, f"Expected bundled config '{expected}' not found in configs/"


# ─────────────────────────────────────────────────────────────
# Per-config tests — parameterised so each file is a separate test case
# ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("config_path", config_files, ids=[f.name for f in config_files])
class TestConfigSchema:
    def test_is_valid_json(self, config_path: Path):
        """File must be parseable as JSON."""
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            pytest.fail(f"{config_path.name} is not valid JSON: {e}")
        assert isinstance(data, dict)

    def test_passes_schema_validation(self, config_path: Path, schema: dict):
        """File must conform to selector_schema.json."""
        data = json.loads(config_path.read_text(encoding="utf-8"))
        try:
            jsonschema.validate(instance=data, schema=schema)
        except jsonschema.ValidationError as e:
            pytest.fail(
                f"{config_path.name} failed schema validation:\n"
                f"  Field path: {' → '.join(str(p) for p in e.absolute_path)}\n"
                f"  Error: {e.message}"
            )

    def test_loads_via_load_config(self, config_path: Path):
        """load_config() must succeed and return a ScrapeConfig."""
        try:
            cfg = load_config(config_path)
        except Exception as e:
            pytest.fail(f"load_config({config_path.name}) raised: {e}")
        assert isinstance(cfg, ScrapeConfig)

    def test_has_site_domain(self, config_path: Path):
        cfg = load_config(config_path)
        assert cfg.site_domain.strip(), f"{config_path.name}: site_domain is empty"

    def test_has_version(self, config_path: Path):
        cfg = load_config(config_path)
        assert cfg.version.strip(), f"{config_path.name}: version is empty"

    def test_has_at_least_one_detail_field(self, config_path: Path):
        cfg = load_config(config_path)
        assert len(cfg.detail) >= 1, f"{config_path.name}: no detail fields defined"

    def test_all_detail_fields_have_names(self, config_path: Path):
        cfg = load_config(config_path)
        for i, fs in enumerate(cfg.detail):
            assert fs.field.strip(), f"{config_path.name}: detail[{i}] has empty field name"

    def test_all_detail_fields_have_selectors(self, config_path: Path):
        """Every field must have either selector or selectors (not both empty)."""
        cfg = load_config(config_path)
        for fs in cfg.detail:
            has_sel  = bool(fs.selector.strip())
            has_sels = bool(fs.selectors)
            assert has_sel or has_sels, (
                f"{config_path.name}: field '{fs.field}' has neither 'selector' nor 'selectors'"
            )

    def test_listing_has_item_link_selector(self, config_path: Path):
        cfg = load_config(config_path)
        assert cfg.listing.item_link_selector.strip(), (
            f"{config_path.name}: listing.item_link_selector is empty"
        )

    def test_fetcher_values_are_valid(self, config_path: Path):
        cfg = load_config(config_path)
        valid = {"static", "stealthy", "dynamic"}
        assert cfg.fetcher in valid, f"{config_path.name}: fetcher='{cfg.fetcher}' not in {valid}"
        assert cfg.listing_fetcher in valid, (
            f"{config_path.name}: listing_fetcher='{cfg.listing_fetcher}' not in {valid}"
        )

    def test_delay_min_lte_delay_max(self, config_path: Path):
        cfg = load_config(config_path)
        assert cfg.delay_min <= cfg.delay_max, (
            f"{config_path.name}: delay_min ({cfg.delay_min}) > delay_max ({cfg.delay_max})"
        )

    def test_concurrency_positive(self, config_path: Path):
        cfg = load_config(config_path)
        assert cfg.concurrency >= 1, f"{config_path.name}: concurrency must be >= 1"

    def test_detail_field_names_are_unique(self, config_path: Path):
        cfg = load_config(config_path)
        names = [fs.field for fs in cfg.detail]
        duplicates = {n for n in names if names.count(n) > 1}
        assert not duplicates, (
            f"{config_path.name}: duplicate field names: {duplicates}"
        )

    def test_no_empty_selectors_in_selectors_list(self, config_path: Path):
        """Composite fields should not have empty strings in their selectors list."""
        cfg = load_config(config_path)
        for fs in cfg.detail:
            for sel in fs.selectors:
                assert sel.strip(), (
                    f"{config_path.name}: field '{fs.field}' has empty string in 'selectors' list"
                )


class TestWooCommerceConfig:
    """Dedicated schema and storefront selector checks for woocommerce_generic.json."""

    WC_PATH = CONFIGS_DIR / "woocommerce_generic.json"

    def test_woocommerce_config_schema_and_load(self, schema: dict):
        data = json.loads(self.WC_PATH.read_text(encoding="utf-8"))
        jsonschema.validate(instance=data, schema=schema)
        cfg = load_config(self.WC_PATH)
        assert cfg.site_domain == "woocommerce-generic"
        assert cfg.fetcher == "stealthy"
        assert cfg.listing_fetcher == "stealthy"

    def test_woocommerce_listing_pagination_selectors(self):
        cfg = load_config(self.WC_PATH)
        assert "woocommerce-LoopProduct-link" in cfg.listing.item_link_selector
        assert cfg.listing.next_page_selector is not None
        assert "woocommerce-pagination" in cfg.listing.next_page_selector
        assert cfg.listing.scroll_trigger is False

    def test_woocommerce_expected_detail_fields(self):
        cfg = load_config(self.WC_PATH)
        expected_fields = {
            "title",
            "price",
            "regular_price",
            "description",
            "short_description",
            "sku",
            "categories",
            "tags",
            "image_urls",
            "availability",
            "rating",
        }
        assert expected_fields.issubset(set(cfg.detail_fields))
        by_field = {fs.field: fs for fs in cfg.detail}
        assert by_field["image_urls"].multiple is True
        assert by_field["image_urls"].attribute == "src"
        assert by_field["categories"].multiple is True
        assert by_field["tags"].multiple is True

    def test_woocommerce_config_summary(self):
        cfg = load_config(self.WC_PATH)
        summary = config_summary(cfg)
        assert summary["Domain"] == "woocommerce-generic"
        assert summary["Pagination"] == "yes"


class TestBigCommerceConfig:
    """Dedicated schema and storefront selector checks for bigcommerce_generic.json."""

    BC_PATH = CONFIGS_DIR / "bigcommerce_generic.json"

    def test_bigcommerce_config_schema_and_load(self, schema: dict):
        data = json.loads(self.BC_PATH.read_text(encoding="utf-8"))
        jsonschema.validate(instance=data, schema=schema)
        cfg = load_config(self.BC_PATH)
        assert cfg.site_domain == "bigcommerce-generic"
        assert cfg.fetcher == "stealthy"
        assert cfg.listing_fetcher == "stealthy"

    def test_bigcommerce_listing_pagination_selectors(self):
        cfg = load_config(self.BC_PATH)
        assert "productGrid" in cfg.listing.item_link_selector
        assert cfg.listing.next_page_selector is not None
        assert "pagination-item--next" in cfg.listing.next_page_selector
        assert cfg.listing.scroll_trigger is False

    def test_bigcommerce_expected_detail_fields(self):
        cfg = load_config(self.BC_PATH)
        expected_fields = {
            "title",
            "price",
            "regular_price",
            "description",
            "sku",
            "brand",
            "categories",
            "image_urls",
            "availability",
            "rating",
        }
        assert expected_fields.issubset(set(cfg.detail_fields))
        by_field = {fs.field: fs for fs in cfg.detail}
        assert by_field["image_urls"].multiple is True
        assert by_field["image_urls"].attribute == "src"
        assert by_field["categories"].multiple is True

    def test_bigcommerce_config_summary(self):
        cfg = load_config(self.BC_PATH)
        summary = config_summary(cfg)
        assert summary["Domain"] == "bigcommerce-generic"
        assert summary["Pagination"] == "yes"
