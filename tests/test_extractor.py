"""
tests/test_extractor.py — Unit tests for extractor.py helper functions.

Tests the pure extraction logic that processes a Scrapling page object.
All page/element interactions are mocked — no network access required.
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FieldSelector
from extractor import _get_attr, _extract_from_selector, _extract_field, _extract_item


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def _make_el(text="hello", html="<span>hello</span>", attribs=None) -> MagicMock:
    """Simulate a Scrapling element."""
    el = MagicMock()
    el.text = text
    el.html = html
    el.attrib = attribs or {}
    return el


def _make_page(css_results=None, css_first_result=None) -> MagicMock:
    """Simulate a Scrapling page."""
    page = MagicMock()
    page.css.return_value = css_results or []
    page.css_first.return_value = css_first_result
    return page


def _make_fs(**kwargs) -> FieldSelector:
    """Build a FieldSelector with defaults."""
    defaults = dict(
        field="title",
        selector="h1",
        selectors=[],
        attribute="text",
        multiple=False,
        separator=";",
        strip=True,
    )
    defaults.update(kwargs)
    return FieldSelector(**defaults)


# ─────────────────────────────────────────────────────────────
# _get_attr
# ─────────────────────────────────────────────────────────────

class TestGetAttr:
    def test_text_attribute(self):
        el = _make_el(text="Widget Pro")
        assert _get_attr(el, "text") == "Widget Pro"

    def test_html_attribute(self):
        el = _make_el(html="<b>bold</b>")
        assert _get_attr(el, "html") == "<b>bold</b>"

    def test_named_attribute_present(self):
        el = _make_el(attribs={"src": "https://cdn.example.com/img.jpg"})
        assert _get_attr(el, "src") == "https://cdn.example.com/img.jpg"

    def test_named_attribute_missing_returns_none(self):
        el = _make_el(attribs={})
        assert _get_attr(el, "data-price") is None

    def test_named_attribute_empty_string(self):
        el = _make_el(attribs={"href": ""})
        assert _get_attr(el, "href") == ""


# ─────────────────────────────────────────────────────────────
# _extract_from_selector — single mode (multiple=False)
# ─────────────────────────────────────────────────────────────

class TestExtractFromSelectorSingle:
    def test_returns_first_match_text(self):
        el = _make_el(text="  Widget Pro  ")
        page = _make_page(css_first_result=el)
        fs = _make_fs(attribute="text", multiple=False, strip=True)
        result = _extract_from_selector(page, "h1", fs)
        assert result == ["Widget Pro"]

    def test_strips_whitespace_when_strip_true(self):
        el = _make_el(text="  padded  ")
        page = _make_page(css_first_result=el)
        fs = _make_fs(attribute="text", multiple=False, strip=True)
        result = _extract_from_selector(page, "h1", fs)
        assert result == ["padded"]

    def test_does_not_strip_when_strip_false(self):
        el = _make_el(text="  padded  ")
        page = _make_page(css_first_result=el)
        fs = _make_fs(attribute="text", multiple=False, strip=False)
        result = _extract_from_selector(page, "h1", fs)
        assert result == ["  padded  "]

    def test_returns_empty_when_no_element(self):
        page = _make_page(css_first_result=None)
        fs = _make_fs(multiple=False)
        result = _extract_from_selector(page, "h1", fs)
        assert result == []

    def test_returns_empty_when_text_is_empty_string(self):
        el = _make_el(text="")
        page = _make_page(css_first_result=el)
        fs = _make_fs(attribute="text", multiple=False)
        result = _extract_from_selector(page, "h1", fs)
        assert result == []

    def test_named_attribute_extracted(self):
        el = _make_el(attribs={"src": "https://img.example.com/photo.jpg"})
        page = _make_page(css_first_result=el)
        fs = _make_fs(attribute="src", multiple=False)
        result = _extract_from_selector(page, "img", fs)
        assert result == ["https://img.example.com/photo.jpg"]


# ─────────────────────────────────────────────────────────────
# _extract_from_selector — multiple mode (multiple=True)
# ─────────────────────────────────────────────────────────────

class TestExtractFromSelectorMultiple:
    def test_collects_all_text_values(self):
        elements = [_make_el(text=f"tag{i}") for i in range(3)]
        page = _make_page(css_results=elements)
        fs = _make_fs(attribute="text", multiple=True)
        result = _extract_from_selector(page, "span.tag", fs)
        assert result == ["tag0", "tag1", "tag2"]

    def test_skips_empty_text_elements(self):
        elements = [_make_el(text="a"), _make_el(text=""), _make_el(text="b")]
        page = _make_page(css_results=elements)
        fs = _make_fs(attribute="text", multiple=True, strip=True)
        result = _extract_from_selector(page, "span", fs)
        assert result == ["a", "b"]

    def test_collects_src_attributes_from_images(self):
        elements = [
            _make_el(attribs={"src": f"https://cdn.com/img{i}.jpg"})
            for i in range(3)
        ]
        page = _make_page(css_results=elements)
        fs = _make_fs(attribute="src", multiple=True)
        result = _extract_from_selector(page, "img.gallery", fs)
        assert result == [
            "https://cdn.com/img0.jpg",
            "https://cdn.com/img1.jpg",
            "https://cdn.com/img2.jpg",
        ]

    def test_empty_page_returns_empty(self):
        page = _make_page(css_results=[])
        fs = _make_fs(multiple=True)
        result = _extract_from_selector(page, "span.tag", fs)
        assert result == []


# ─────────────────────────────────────────────────────────────
# _extract_field
# ─────────────────────────────────────────────────────────────

class TestExtractField:
    def test_single_field_returns_first_value(self):
        el = _make_el(text="Widget Pro")
        page = _make_page(css_first_result=el)
        fs = _make_fs(selector="h1", attribute="text", multiple=False)
        assert _extract_field(page, fs) == "Widget Pro"

    def test_single_field_multiple_joins_with_separator(self):
        elements = [_make_el(text=f"img{i}.jpg") for i in range(3)]
        page = _make_page(css_results=elements)
        fs = _make_fs(selector="img", attribute="text", multiple=True, separator=";")
        assert _extract_field(page, fs) == "img0.jpg;img1.jpg;img2.jpg"

    def test_single_field_custom_separator(self):
        elements = [_make_el(text="red"), _make_el(text="blue")]
        page = _make_page(css_results=elements)
        fs = _make_fs(selector="span.color", attribute="text", multiple=True, separator=", ")
        assert _extract_field(page, fs) == "red, blue"

    def test_composite_field_merges_selectors(self):
        """Composite field runs two selectors and joins results."""
        # css_first returns different values based on selector call order
        call_count = {"n": 0}
        def fake_css_first(sel):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return _make_el(text="Antique Desk")
            return _make_el(text="Victorian circa 1880")

        page = MagicMock()
        page.css.side_effect = lambda sel: []
        page.css_first.side_effect = fake_css_first

        fs = _make_fs(
            field="title",
            selector="",
            selectors=["h1.title", "span.subtitle"],
            attribute="text",
            multiple=False,
            separator=" — ",
        )
        result = _extract_field(page, fs)
        assert result == "Antique Desk — Victorian circa 1880"

    def test_composite_field_skips_empty_selectors(self):
        """Empty results from one selector are excluded from output."""
        call_count = {"n": 0}
        def fake_css_first(sel):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return _make_el(text="Main Title")
            return None  # Second selector finds nothing

        page = MagicMock()
        page.css.side_effect = lambda sel: []
        page.css_first.side_effect = fake_css_first

        fs = _make_fs(
            field="title",
            selector="",
            selectors=["h1", "h2.missing"],
            attribute="text",
            multiple=False,
            separator=" — ",
        )
        result = _extract_field(page, fs)
        assert result == "Main Title"

    def test_no_match_returns_empty_string(self):
        page = _make_page(css_first_result=None)
        fs = _make_fs(selector="h1.missing")
        assert _extract_field(page, fs) == ""

    def test_broken_selector_returns_empty_not_crash(self):
        """If css raises, _extract_field catches it and returns empty."""
        page = MagicMock()
        page.css_first.side_effect = RuntimeError("bad selector")
        fs = _make_fs(selector="[invalid(]")
        # Should not raise
        result = _extract_field(page, fs)
        assert result == ""


# ─────────────────────────────────────────────────────────────
# _extract_item
# ─────────────────────────────────────────────────────────────

class TestExtractItem:
    def _make_cfg(self, fields: list[FieldSelector]):
        """Minimal ScrapeConfig stand-in."""
        cfg = MagicMock()
        cfg.detail = fields
        return cfg

    def test_url_always_present(self):
        page = _make_page(css_first_result=None)
        cfg = self._make_cfg([])
        result = _extract_item(page, "https://example.com/item/1", cfg)
        assert result["_url"] == "https://example.com/item/1"

    def test_all_fields_extracted(self):
        # First css_first => title, second => price
        call_count = {"n": 0}
        def fake_css_first(sel):
            call_count["n"] += 1
            return _make_el(text=["Widget Pro", "$99"][call_count["n"] - 1])

        page = MagicMock()
        page.css_first.side_effect = fake_css_first
        page.css.return_value = []

        fs_title = _make_fs(field="title", selector="h1", multiple=False)
        fs_price = _make_fs(field="price", selector="span.price", multiple=False)
        cfg = self._make_cfg([fs_title, fs_price])

        result = _extract_item(page, "https://example.com/item/1", cfg)
        assert "_url" in result
        assert "title" in result
        assert "price" in result

    def test_field_failure_yields_empty_string_not_crash(self):
        """A field that throws should give '' not propagate exception."""
        page = MagicMock()
        page.css_first.side_effect = RuntimeError("boom")
        page.css.side_effect = RuntimeError("boom")

        fs = _make_fs(field="title", selector="h1")
        cfg = self._make_cfg([fs])
        result = _extract_item(page, "https://example.com/item", cfg)
        assert result["title"] == ""
        assert result["_url"] == "https://example.com/item"
