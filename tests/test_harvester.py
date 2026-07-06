"""
tests/test_harvester.py — Unit tests for harvester.py helper functions.

Focuses on the pure/testable functions that don't require network access:
  - _normalise_url
  - _extract_links_from_page
  - _get_next_page_url
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import ListingConfig
from harvester import _normalise_url, _extract_links_from_page, _get_next_page_url


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def _make_listing(**kwargs) -> ListingConfig:
    """Build a minimal ListingConfig with sensible defaults."""
    defaults = dict(
        item_link_selector="a.product",
        item_link_attribute="href",
        item_link_prefix="",
        next_page_selector=None,
        next_page_attribute="href",
        scroll_trigger=False,
        scroll_target_selector=None,
        scroll_max_pages=500,
        max_pages=500,
    )
    defaults.update(kwargs)
    return ListingConfig(**defaults)


def _make_el(href: str = "", text: str = "") -> MagicMock:
    """Simulate a Scrapling element with .attrib and .text."""
    el = MagicMock()
    el.attrib = {"href": href}
    el.text = text
    return el


def _make_page(elements: list, first_el=None) -> MagicMock:
    """Simulate a Scrapling page with .css() and .css_first()."""
    page = MagicMock()
    page.css.return_value = elements
    page.css_first.return_value = first_el
    return page


# ─────────────────────────────────────────────────────────────
# _normalise_url
# ─────────────────────────────────────────────────────────────

class TestNormaliseUrl:
    def test_already_absolute_http(self):
        assert _normalise_url("http://example.com/item", "", "http://example.com/shop") == "http://example.com/item"

    def test_already_absolute_https(self):
        assert _normalise_url("https://example.com/item", "", "https://example.com/shop") == "https://example.com/item"

    def test_relative_with_prefix(self):
        result = _normalise_url("/items/123", "https://example.com", "https://example.com/shop")
        assert result == "https://example.com/items/123"

    def test_relative_with_prefix_trailing_slash(self):
        """Prefix with trailing slash should not double-slash."""
        result = _normalise_url("/items/123", "https://example.com/", "https://example.com/shop")
        assert result == "https://example.com/items/123"

    def test_relative_with_prefix_no_leading_slash(self):
        """href without leading slash should join cleanly."""
        result = _normalise_url("items/123", "https://example.com", "https://example.com/shop")
        assert result == "https://example.com/items/123"

    def test_relative_no_prefix_uses_base_url(self):
        """Falls back to urljoin with base_url if no prefix."""
        result = _normalise_url("/items/123", "", "https://example.com/shop/page2")
        assert result == "https://example.com/items/123"

    def test_relative_path_urljoin(self):
        """Relative path without leading slash uses urljoin correctly."""
        result = _normalise_url("../../items/123", "", "https://example.com/a/b/c")
        # urljoin resolves the relative path
        assert "items/123" in result

    def test_empty_prefix_and_absolute_href(self):
        """Absolute href always wins, prefix and base irrelevant."""
        result = _normalise_url("https://cdn.example.com/img.jpg", "https://other.com", "https://base.com")
        assert result == "https://cdn.example.com/img.jpg"


# ─────────────────────────────────────────────────────────────
# _extract_links_from_page
# ─────────────────────────────────────────────────────────────

class TestExtractLinksFromPage:
    def test_extracts_href_attributes(self):
        lst = _make_listing(item_link_selector="a.item", item_link_attribute="href")
        elements = [
            _make_el(href="https://example.com/item/1"),
            _make_el(href="https://example.com/item/2"),
        ]
        page = _make_page(elements)
        links = _extract_links_from_page(page, lst, "https://example.com/shop")
        assert links == ["https://example.com/item/1", "https://example.com/item/2"]
        page.css.assert_called_once_with("a.item")

    def test_extracts_text_attribute(self):
        lst = _make_listing(item_link_attribute="text")
        el = MagicMock()
        el.text = "https://example.com/item/1"
        el.attrib = {}
        page = _make_page([el])
        links = _extract_links_from_page(page, lst, "https://example.com")
        assert links == ["https://example.com/item/1"]

    def test_skips_empty_hrefs(self):
        lst = _make_listing(item_link_attribute="href")
        elements = [_make_el(href=""), _make_el(href="https://example.com/item/1")]
        page = _make_page(elements)
        links = _extract_links_from_page(page, lst, "https://example.com")
        assert links == ["https://example.com/item/1"]

    def test_normalises_relative_hrefs(self):
        lst = _make_listing(item_link_attribute="href", item_link_prefix="https://example.com")
        elements = [_make_el(href="/item/1"), _make_el(href="/item/2")]
        page = _make_page(elements)
        links = _extract_links_from_page(page, lst, "https://example.com/shop")
        assert links == ["https://example.com/item/1", "https://example.com/item/2"]

    def test_empty_page_returns_empty_list(self):
        lst = _make_listing()
        page = _make_page([])
        links = _extract_links_from_page(page, lst, "https://example.com")
        assert links == []

    def test_strips_whitespace_from_href(self):
        lst = _make_listing(item_link_attribute="href")
        el = MagicMock()
        el.attrib = {"href": "  https://example.com/item  "}
        el.text = ""
        page = _make_page([el])
        links = _extract_links_from_page(page, lst, "https://example.com")
        assert links == ["https://example.com/item"]


# ─────────────────────────────────────────────────────────────
# _get_next_page_url
# ─────────────────────────────────────────────────────────────

class TestGetNextPageUrl:
    def test_returns_none_when_no_selector_configured(self):
        lst = _make_listing(next_page_selector=None)
        page = _make_page([])
        assert _get_next_page_url(page, lst, "https://example.com") is None

    def test_returns_none_when_element_not_found(self):
        lst = _make_listing(next_page_selector="a.next")
        page = _make_page([], first_el=None)
        assert _get_next_page_url(page, lst, "https://example.com") is None

    def test_returns_absolute_href(self):
        lst = _make_listing(next_page_selector="a.next", next_page_attribute="href")
        el = _make_el(href="https://example.com/shop?page=2")
        page = _make_page([], first_el=el)
        result = _get_next_page_url(page, lst, "https://example.com/shop")
        assert result == "https://example.com/shop?page=2"

    def test_returns_none_for_empty_href(self):
        lst = _make_listing(next_page_selector="a.next", next_page_attribute="href")
        el = _make_el(href="")
        page = _make_page([], first_el=el)
        assert _get_next_page_url(page, lst, "https://example.com") is None

    def test_uses_text_attribute_for_next_page(self):
        lst = _make_listing(next_page_selector="a.next", next_page_attribute="text")
        el = MagicMock()
        el.text = "https://example.com/shop?page=2"
        el.attrib = {}
        page = _make_page([], first_el=el)
        result = _get_next_page_url(page, lst, "https://example.com/shop")
        assert result == "https://example.com/shop?page=2"

    def test_normalises_relative_next_page_url(self):
        lst = _make_listing(
            next_page_selector="a.next",
            next_page_attribute="href",
            item_link_prefix="",
        )
        el = _make_el(href="/shop?page=2")
        page = _make_page([], first_el=el)
        result = _get_next_page_url(page, lst, "https://example.com/shop")
        assert result == "https://example.com/shop?page=2"
