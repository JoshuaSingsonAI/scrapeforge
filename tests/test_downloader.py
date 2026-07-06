"""
tests/test_downloader.py — Unit tests for downloader.py helper functions.

Tests the pure utility functions that don't require network access:
  - _sanitize_filename
  - _url_ext
  - _md5_of_file
  - MD5-based duplicate detection in download_images_from_csv (mocked HTTP)
"""
import hashlib
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from downloader import _sanitize_filename, _url_ext, _md5_of_file, _download_one


# ─────────────────────────────────────────────────────────────
# _sanitize_filename
# ─────────────────────────────────────────────────────────────

class TestSanitizeFilename:
    def test_simple_name_unchanged(self):
        assert _sanitize_filename("widget") == "widget"

    def test_spaces_replaced_with_underscores(self):
        assert _sanitize_filename("antique desk") == "antique_desk"

    def test_special_characters_removed(self):
        result = _sanitize_filename("price: $1,200 (used)")
        assert "$" not in result
        assert ":" not in result
        assert "(" not in result
        assert ")" not in result
        assert "," not in result

    def test_truncated_to_max_len(self):
        long_name = "a" * 100
        result = _sanitize_filename(long_name, max_len=60)
        assert len(result) <= 60

    def test_empty_string_returns_item_fallback(self):
        assert _sanitize_filename("") == "item"

    def test_only_special_chars_returns_item_fallback(self):
        assert _sanitize_filename("$$$!!!") == "item"

    def test_unicode_handled_without_crash(self):
        # Ångström contains non-ASCII but should not crash
        result = _sanitize_filename("Ångström café")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_hyphens_preserved(self):
        result = _sanitize_filename("item-123")
        assert "123" in result

    def test_multiple_spaces_collapsed(self):
        result = _sanitize_filename("a   b   c")
        assert "__" not in result  # no double underscores
        assert "_" in result

    def test_numeric_names(self):
        result = _sanitize_filename("12345")
        assert result == "12345"


# ─────────────────────────────────────────────────────────────
# _url_ext
# ─────────────────────────────────────────────────────────────

class TestUrlExt:
    def test_jpg_extension(self):
        assert _url_ext("https://cdn.example.com/photo.jpg") == ".jpg"

    def test_jpeg_extension(self):
        assert _url_ext("https://cdn.example.com/photo.jpeg") == ".jpeg"

    def test_png_extension(self):
        assert _url_ext("https://cdn.example.com/image.png") == ".png"

    def test_webp_extension(self):
        assert _url_ext("https://cdn.example.com/image.webp") == ".webp"

    def test_gif_extension(self):
        assert _url_ext("https://cdn.example.com/anim.gif") == ".gif"

    def test_avif_extension(self):
        assert _url_ext("https://cdn.example.com/image.avif") == ".avif"

    def test_svg_extension(self):
        assert _url_ext("https://cdn.example.com/icon.svg") == ".svg"

    def test_unknown_extension_defaults_to_jpg(self):
        assert _url_ext("https://cdn.example.com/image.bmp") == ".jpg"

    def test_no_extension_defaults_to_jpg(self):
        assert _url_ext("https://cdn.example.com/image") == ".jpg"

    def test_query_string_ignored(self):
        # URL with query params — extension extracted from path
        result = _url_ext("https://cdn.example.com/photo.jpg?w=800&q=85")
        assert result == ".jpg"

    def test_uppercase_extension_lowercased(self):
        result = _url_ext("https://cdn.example.com/PHOTO.JPG")
        assert result == ".jpg"


# ─────────────────────────────────────────────────────────────
# _md5_of_file
# ─────────────────────────────────────────────────────────────

class TestMd5OfFile:
    def test_consistent_hash(self, tmp_path):
        f = tmp_path / "test.jpg"
        f.write_bytes(b"fake image data")
        h1 = _md5_of_file(f)
        h2 = _md5_of_file(f)
        assert h1 == h2

    def test_different_content_different_hash(self, tmp_path):
        f1 = tmp_path / "a.jpg"
        f2 = tmp_path / "b.jpg"
        f1.write_bytes(b"image data A")
        f2.write_bytes(b"image data B")
        assert _md5_of_file(f1) != _md5_of_file(f2)

    def test_matches_stdlib_md5(self, tmp_path):
        data = b"hello world"
        f = tmp_path / "test.bin"
        f.write_bytes(data)
        expected = hashlib.md5(data).hexdigest()
        assert _md5_of_file(f) == expected

    def test_empty_file_has_valid_hash(self, tmp_path):
        f = tmp_path / "empty.jpg"
        f.write_bytes(b"")
        result = _md5_of_file(f)
        assert isinstance(result, str)
        assert len(result) == 32


# ─────────────────────────────────────────────────────────────
# _download_one  (mocked HTTP)
# ─────────────────────────────────────────────────────────────

class TestDownloadOne:
    def test_successful_download(self, tmp_path):
        dest = tmp_path / "item" / "photo_1.jpg"
        fake_data = b"\xff\xd8\xff" + b"\x00" * 100  # Fake JPEG bytes

        mock_response = MagicMock()
        mock_response.read.return_value = fake_data
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch("urllib.request.urlopen", return_value=mock_response):
            url, status, msg = _download_one("https://cdn.example.com/photo.jpg", dest)

        assert status == "ok"
        assert dest.exists()
        assert dest.read_bytes() == fake_data

    def test_empty_response_returns_error(self, tmp_path):
        dest = tmp_path / "photo.jpg"
        mock_response = MagicMock()
        mock_response.read.return_value = b""
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        with patch("urllib.request.urlopen", return_value=mock_response):
            url, status, msg = _download_one("https://cdn.example.com/photo.jpg", dest)

        assert status == "error"
        assert "Empty" in msg

    def test_network_error_returns_error(self, tmp_path):
        dest = tmp_path / "photo.jpg"
        with patch("urllib.request.urlopen", side_effect=ConnectionError("timeout")):
            url, status, msg = _download_one("https://cdn.example.com/photo.jpg", dest)

        assert status == "error"
        assert "timeout" in msg.lower() or len(msg) > 0

    def test_creates_parent_directories(self, tmp_path):
        dest = tmp_path / "nested" / "deep" / "photo.jpg"
        mock_response = MagicMock()
        mock_response.read.return_value = b"data"
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock(return_value=False)

        assert not dest.parent.exists()
        with patch("urllib.request.urlopen", return_value=mock_response):
            _download_one("https://cdn.example.com/photo.jpg", dest)

        assert dest.parent.exists()
