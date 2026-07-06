"""
tests/test_exporter.py — Unit tests for exporter.py helper functions.

Tests the data transformation logic without needing a database or real CSV:
  - _build_dataframe  — column ordering, missing fields, extras
  - export_csv / export_excel  — integration with mock records + temp files
"""
import json
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FieldSelector, ListingConfig, ScrapeConfig
from exporter import _build_dataframe, export_csv, export_json, export_excel


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def _make_cfg(fields: list[str]) -> ScrapeConfig:
    """Minimal ScrapeConfig with the given field names."""
    detail = [
        FieldSelector(field=f, selector=f"#{f}", selectors=[], attribute="text")
        for f in fields
    ]
    listing = ListingConfig(item_link_selector="a")
    return ScrapeConfig(
        site_domain="example.com",
        version="1.0",
        listing=listing,
        detail=detail,
    )


def _make_records(n: int, fields: list[str]) -> list[dict]:
    """Generate n synthetic records with _url and the given fields."""
    return [
        {"_url": f"https://example.com/item/{i}", **{f: f"val_{f}_{i}" for f in fields}}
        for i in range(n)
    ]


# ─────────────────────────────────────────────────────────────
# _build_dataframe
# ─────────────────────────────────────────────────────────────

class TestBuildDataframe:
    def test_empty_records_returns_empty_dataframe(self):
        cfg = _make_cfg(["title", "price"])
        df = _build_dataframe([], cfg)
        assert df.empty

    def test_column_order_url_first_then_fields(self):
        cfg = _make_cfg(["title", "price", "description"])
        records = _make_records(2, ["title", "price", "description"])
        df = _build_dataframe(records, cfg)
        assert list(df.columns[:4]) == ["_url", "title", "price", "description"]

    def test_missing_field_filled_with_empty_string(self):
        cfg = _make_cfg(["title", "price", "material"])
        records = [{"_url": "https://example.com/1", "title": "Widget", "price": "$10"}]
        # 'material' is missing from the record
        df = _build_dataframe(records, cfg)
        assert "material" in df.columns
        assert df["material"].iloc[0] == ""

    def test_extra_fields_appended_after_config_fields(self):
        cfg = _make_cfg(["title", "price"])
        records = [{"_url": "https://example.com/1", "title": "Widget", "price": "$10", "unknown_extra": "bonus"}]
        df = _build_dataframe(records, cfg)
        cols = list(df.columns)
        # _url and config fields come first
        assert cols[0] == "_url"
        assert cols[1] == "title"
        assert cols[2] == "price"
        # extra column is at the end
        assert "unknown_extra" in cols
        assert cols.index("unknown_extra") > cols.index("price")

    def test_all_records_present(self):
        cfg = _make_cfg(["title"])
        records = _make_records(10, ["title"])
        df = _build_dataframe(records, cfg)
        assert len(df) == 10

    def test_url_column_values_preserved(self):
        cfg = _make_cfg(["title"])
        records = _make_records(3, ["title"])
        df = _build_dataframe(records, cfg)
        for i, row in df.iterrows():
            assert row["_url"] == f"https://example.com/item/{i}"

    def test_no_url_column_in_records_handled(self):
        """If records don't have _url, dataframe still builds without crashing."""
        cfg = _make_cfg(["title"])
        records = [{"title": "Widget"}]
        df = _build_dataframe(records, cfg)
        assert "title" in df.columns
        assert len(df) == 1


# ─────────────────────────────────────────────────────────────
# export_csv  (writes to a real temp file, mocks DB calls)
# ─────────────────────────────────────────────────────────────

class TestExportCsv:
    def test_csv_created_from_jsonl(self, tmp_path):
        cfg = _make_cfg(["title", "price"])
        records = _make_records(5, ["title", "price"])

        # Write a real JSONL buffer
        jsonl = tmp_path / "results_buffer.jsonl"
        with open(jsonl, "wb") as fh:
            import orjson
            for r in records:
                fh.write(orjson.dumps(r) + b"\n")

        output_dir = tmp_path / "out"
        csv_path = export_csv("fake-job-id", cfg, output_dir, jsonl_path=jsonl)

        assert csv_path.exists()
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
        assert len(df) == 5
        assert "title" in df.columns
        assert "price" in df.columns

    def test_csv_utf8_bom_encoding(self, tmp_path):
        """CSV must be UTF-8 BOM for Excel compatibility."""
        cfg = _make_cfg(["title"])
        records = [{"_url": "https://example.com/1", "title": "Ångström café"}]
        jsonl = tmp_path / "buf.jsonl"
        import orjson
        with open(jsonl, "wb") as fh:
            fh.write(orjson.dumps(records[0]) + b"\n")

        csv_path = export_csv("fake-job", cfg, tmp_path / "out", jsonl_path=jsonl)
        # UTF-8 BOM files start with EF BB BF
        raw = csv_path.read_bytes()
        assert raw[:3] == b"\xef\xbb\xbf", "CSV must start with UTF-8 BOM"

    def test_csv_column_order_matches_config(self, tmp_path):
        fields = ["title", "price", "material", "description"]
        cfg = _make_cfg(fields)
        records = _make_records(3, fields)
        import orjson
        jsonl = tmp_path / "buf.jsonl"
        with open(jsonl, "wb") as fh:
            for r in records:
                fh.write(orjson.dumps(r) + b"\n")

        csv_path = export_csv("fake-job", cfg, tmp_path / "out", jsonl_path=jsonl)
        df = pd.read_csv(csv_path, encoding="utf-8-sig")
        expected = ["_url"] + fields
        assert list(df.columns[:5]) == expected


# ─────────────────────────────────────────────────────────────
# export_excel  (similar, checks .xlsx output)
# ─────────────────────────────────────────────────────────────

class TestExportExcel:
    def test_excel_created_from_jsonl(self, tmp_path):
        cfg = _make_cfg(["title", "price"])
        records = _make_records(4, ["title", "price"])
        import orjson
        jsonl = tmp_path / "buf.jsonl"
        with open(jsonl, "wb") as fh:
            for r in records:
                fh.write(orjson.dumps(r) + b"\n")

        excel_path = export_excel("fake-job", cfg, tmp_path / "out", jsonl_path=jsonl)
        assert excel_path.exists()
        assert excel_path.suffix == ".xlsx"

    def test_excel_row_count(self, tmp_path):
        cfg = _make_cfg(["title"])
        records = _make_records(7, ["title"])
        import orjson
        jsonl = tmp_path / "buf.jsonl"
        with open(jsonl, "wb") as fh:
            for r in records:
                fh.write(orjson.dumps(r) + b"\n")

        excel_path = export_excel("fake-job", cfg, tmp_path / "out", jsonl_path=jsonl)
        df = pd.read_excel(excel_path)
        assert len(df) == 7


# ─────────────────────────────────────────────────────────────
# export_json
# ─────────────────────────────────────────────────────────────

class TestExportJson:
    def test_json_created_from_db(self, tmp_path, monkeypatch):
        """Patch get_all_results to avoid needing a real DB."""
        import orjson

        records = _make_records(3, ["title", "price"])

        def fake_get_all_results(job_id, db_path):
            return [{"raw_json": orjson.dumps(r).decode(), "url": r["_url"]} for r in records]

        monkeypatch.setattr("exporter.get_all_results", fake_get_all_results)

        cfg = _make_cfg(["title", "price"])
        output_dir = tmp_path / "out"
        json_path = export_json("fake-job", cfg, output_dir)

        assert json_path.exists()
        data = orjson.loads(json_path.read_bytes())
        assert len(data) == 3
        assert data[0]["title"] == "val_title_0"
