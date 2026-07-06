"""
tests/test_ai_enricher.py — Unit tests for ai_enricher.py

Covers all non-network functions with mocks:
  • _supports_vision           — model name detection
  • _get_base64_image          — URL fetch + base64 encode
  • _build_prompt              — prompt construction (all branches)
  • _parse_response            — JSON extraction from LLM output (all edge cases)
  • ollama_best_model          — preference ordering
  • ollama_list_models         — API response parsing
  • _generate                  — HTTP request payload + error handling
  • enrich_records             — full async pipeline (happy path, skips, Ollama down)
  • enrich_records_sync        — sync wrapper
"""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from ai_enricher import (
    _build_prompt,
    _generate,
    _get_base64_image,
    _parse_response,
    _supports_vision,
    enrich_records,
    enrich_records_sync,
    ollama_best_model,
    ollama_list_models,
)


# ══════════════════════════════════════════════════════════════════════════════
# _supports_vision
# ══════════════════════════════════════════════════════════════════════════════

class TestSupportsVision:
    def test_llava_is_vision(self):
        assert _supports_vision("llava")

    def test_llava_variant_is_vision(self):
        assert _supports_vision("llava:7b")

    def test_moondream_is_vision(self):
        assert _supports_vision("moondream")

    def test_minicpm_v_is_vision(self):
        assert _supports_vision("minicpm-v")

    def test_mllama_is_vision(self):
        assert _supports_vision("mllama")

    def test_bakllava_is_vision(self):
        assert _supports_vision("bakllava")

    def test_vision_keyword_is_vision(self):
        assert _supports_vision("llama3.2-vision")

    def test_llama3_not_vision(self):
        assert not _supports_vision("llama3.2")

    def test_mistral_not_vision(self):
        assert not _supports_vision("mistral")

    def test_phi3_not_vision(self):
        assert not _supports_vision("phi3")

    def test_empty_string_not_vision(self):
        assert not _supports_vision("")

    def test_case_insensitive(self):
        assert _supports_vision("LLaVA")
        assert _supports_vision("MOONDREAM")


# ══════════════════════════════════════════════════════════════════════════════
# _get_base64_image
# ══════════════════════════════════════════════════════════════════════════════

class TestGetBase64Image:
    @patch("ai_enricher.urllib.request.urlopen")
    def test_returns_base64_of_fetched_bytes(self, mock_urlopen):
        body = b"fake-image-data"
        mock_resp = MagicMock()
        mock_resp.read.return_value = body
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = _get_base64_image("http://example.com/img.jpg")
        assert result == base64.b64encode(body).decode("utf-8")

    @patch("ai_enricher.urllib.request.urlopen", side_effect=Exception("timeout"))
    def test_returns_none_on_network_error(self, _):
        result = _get_base64_image("http://example.com/img.jpg")
        assert result is None

    @patch("ai_enricher.urllib.request.urlopen")
    def test_sends_user_agent_header(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"x"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        _get_base64_image("http://example.com/img.jpg")
        call_args = mock_urlopen.call_args[0][0]
        # urllib.request.Request object
        assert "User-Agent" in call_args.headers or "User-agent" in call_args.headers


# ══════════════════════════════════════════════════════════════════════════════
# _build_prompt
# ══════════════════════════════════════════════════════════════════════════════

class TestBuildPrompt:
    def _record(self, **kwargs) -> dict:
        base = {"title": "Victorian Chair", "price": "$500"}
        base.update(kwargs)
        return base

    def test_returns_empty_when_all_fields_populated(self):
        rec = self._record(category="Furniture", material="Wood")
        prompt = _build_prompt(rec, ["category", "material"], context="", use_vision=False)
        assert prompt == ""

    def test_returns_prompt_when_fields_are_empty(self):
        rec = self._record(category="", material="")
        prompt = _build_prompt(rec, ["category", "material"], context="", use_vision=False)
        assert prompt != ""
        assert '"category"' in prompt
        assert '"material"' in prompt

    def test_only_missing_fields_appear_in_fill_list(self):
        rec = self._record(category="Furniture", material="")
        prompt = _build_prompt(rec, ["category", "material"], context="", use_vision=False)
        # category is already filled → should not appear in fill list
        assert '"category"' not in prompt
        assert '"material"' in prompt

    def test_domain_context_included_when_provided(self):
        rec = self._record(category="")
        prompt = _build_prompt(rec, ["category"], context="Antique furniture from 1stdibs", use_vision=False)
        assert "Antique furniture from 1stdibs" in prompt

    def test_domain_context_absent_when_empty(self):
        rec = self._record(category="")
        prompt = _build_prompt(rec, ["category"], context="", use_vision=False)
        assert "Domain context" not in prompt

    def test_vision_hint_when_use_vision_true(self):
        rec = self._record(category="")
        prompt = _build_prompt(rec, ["category"], context="", use_vision=True)
        assert "product image" in prompt

    def test_no_vision_hint_when_use_vision_false(self):
        rec = self._record(category="")
        prompt = _build_prompt(rec, ["category"], context="", use_vision=False)
        assert "product image" not in prompt

    def test_populated_fields_shown_as_context(self):
        rec = self._record(category="")
        prompt = _build_prompt(rec, ["category"], context="", use_vision=False)
        assert "Victorian Chair" in prompt   # title is populated
        assert "$500" in prompt              # price is populated

    def test_whitespace_only_values_treated_as_missing(self):
        rec = self._record(category="   ", material="")
        prompt = _build_prompt(rec, ["category", "material"], context="", use_vision=False)
        assert '"category"' in prompt
        assert '"material"' in prompt

    def test_json_output_instruction_present(self):
        rec = self._record(category="")
        prompt = _build_prompt(rec, ["category"], context="", use_vision=False)
        assert "JSON" in prompt

    def test_empty_fields_list_returns_empty(self):
        rec = self._record()
        prompt = _build_prompt(rec, [], context="", use_vision=False)
        assert prompt == ""


# ══════════════════════════════════════════════════════════════════════════════
# _parse_response
# ══════════════════════════════════════════════════════════════════════════════

class TestParseResponse:
    def test_parses_clean_json(self):
        raw = '{"category": "Furniture", "material": "Wood"}'
        result = _parse_response(raw, ["category", "material"])
        assert result["category"] == "Furniture"
        assert result["material"] == "Wood"

    def test_strips_markdown_code_fences(self):
        raw = '```json\n{"category": "Furniture"}\n```'
        result = _parse_response(raw, ["category"])
        assert result["category"] == "Furniture"

    def test_strips_plain_code_fences(self):
        raw = "```\n{\"category\": \"Art\"}\n```"
        result = _parse_response(raw, ["category"])
        assert result["category"] == "Art"

    def test_extracts_json_from_surrounding_text(self):
        raw = 'Sure! Here is the answer: {"category": "Lighting"} Hope that helps.'
        result = _parse_response(raw, ["category"])
        assert result["category"] == "Lighting"

    def test_null_value_returns_none(self):
        raw = '{"category": null}'
        result = _parse_response(raw, ["category"])
        assert result["category"] is None

    def test_string_null_returns_none(self):
        raw = '{"category": "null"}'
        result = _parse_response(raw, ["category"])
        assert result["category"] is None

    def test_missing_key_in_response_returns_none(self):
        raw = '{"category": "Furniture"}'
        result = _parse_response(raw, ["category", "material"])
        assert result["category"] == "Furniture"
        assert result["material"] is None

    def test_malformed_json_returns_none_for_all_fields(self):
        raw = "I don't know the answer."
        result = _parse_response(raw, ["category", "material"])
        assert result["category"] is None
        assert result["material"] is None

    def test_empty_string_response_returns_none(self):
        result = _parse_response("", ["category"])
        assert result["category"] is None

    def test_strips_whitespace_from_values(self):
        raw = '{"category": "  Furniture  "}'
        result = _parse_response(raw, ["category"])
        assert result["category"] == "Furniture"

    def test_extra_fields_in_json_ignored(self):
        raw = '{"category": "Art", "extra_field": "ignored", "material": "Bronze"}'
        result = _parse_response(raw, ["category", "material"])
        assert result == {"category": "Art", "material": "Bronze"}
        assert "extra_field" not in result


# ══════════════════════════════════════════════════════════════════════════════
# ollama_list_models
# ══════════════════════════════════════════════════════════════════════════════

class TestOllamaListModels:
    @patch("ai_enricher.urllib.request.urlopen")
    def test_returns_model_names(self, mock_urlopen):
        body = json.dumps({"models": [{"name": "llama3.2"}, {"name": "mistral"}]}).encode()
        mock_resp = MagicMock()
        mock_resp.read.return_value = body
        mock_urlopen.return_value.__enter__ = lambda s: mock_resp
        mock_urlopen.return_value.__exit__ = MagicMock(return_value=False)
        # Simpler: set return_value.read directly
        mock_urlopen.return_value = MagicMock(read=MagicMock(return_value=body))

        result = ollama_list_models()
        # Should be a list of strings
        assert isinstance(result, list)

    @patch("ai_enricher.urllib.request.urlopen", side_effect=Exception("refused"))
    def test_returns_empty_list_on_error(self, _):
        result = ollama_list_models()
        assert result == []

    @patch("ai_enricher.urllib.request.urlopen")
    def test_handles_empty_model_list(self, mock_urlopen):
        body = json.dumps({"models": []}).encode()
        mock_urlopen.return_value = MagicMock(read=MagicMock(return_value=body))
        result = ollama_list_models()
        assert result == []


# ══════════════════════════════════════════════════════════════════════════════
# ollama_best_model
# ══════════════════════════════════════════════════════════════════════════════

class TestOllamaBestModel:
    @patch("ai_enricher.ollama_list_models", return_value=["mistral", "llama3.2", "phi3"])
    def test_prefers_llama3_2_over_mistral(self, _):
        result = ollama_best_model()
        assert result == "llama3.2"

    @patch("ai_enricher.ollama_list_models", return_value=["mistral", "phi3"])
    def test_picks_mistral_when_no_llama(self, _):
        result = ollama_best_model()
        assert result == "mistral"

    @patch("ai_enricher.ollama_list_models", return_value=["llama3.2:3b", "llama3.2"])
    def test_prefers_3b_over_base(self, _):
        result = ollama_best_model()
        assert result == "llama3.2:3b"

    @patch("ai_enricher.ollama_list_models", return_value=[])
    def test_returns_default_when_no_models(self, _):
        result = ollama_best_model()
        # Should return OLLAMA_DEFAULT_MODEL (env default "llama3.2")
        assert isinstance(result, str)
        assert len(result) > 0

    @patch("ai_enricher.ollama_list_models", return_value=["some-unknown-model"])
    def test_returns_first_available_when_none_preferred(self, _):
        result = ollama_best_model()
        assert result == "some-unknown-model"


# ══════════════════════════════════════════════════════════════════════════════
# _generate
# ══════════════════════════════════════════════════════════════════════════════

class TestGenerate:
    @patch("ai_enricher.urllib.request.urlopen")
    def test_sends_correct_payload(self, mock_urlopen):
        response_body = json.dumps({"response": "  Furniture  "}).encode()
        mock_resp = MagicMock()
        mock_resp.read.return_value = response_body
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = _generate("my prompt", "llama3.2")

        assert result == "Furniture"
        # Verify request was made
        mock_urlopen.assert_called_once()
        req = mock_urlopen.call_args[0][0]
        payload = json.loads(req.data)
        assert payload["model"] == "llama3.2"
        assert payload["prompt"] == "my prompt"
        assert payload["stream"] is False

    @patch("ai_enricher.urllib.request.urlopen")
    def test_includes_images_in_payload_when_provided(self, mock_urlopen):
        response_body = json.dumps({"response": "ok"}).encode()
        mock_resp = MagicMock()
        mock_resp.read.return_value = response_body
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        _generate("prompt", "llava", images=["base64data"])

        req = mock_urlopen.call_args[0][0]
        payload = json.loads(req.data)
        assert payload["images"] == ["base64data"]

    @patch("ai_enricher.urllib.request.urlopen")
    def test_omits_images_key_when_no_images(self, mock_urlopen):
        response_body = json.dumps({"response": "ok"}).encode()
        mock_resp = MagicMock()
        mock_resp.read.return_value = response_body
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        _generate("prompt", "llama3.2")

        req = mock_urlopen.call_args[0][0]
        payload = json.loads(req.data)
        assert "images" not in payload

    @patch("ai_enricher.urllib.request.urlopen",
           side_effect=urllib.error.URLError("connection refused"))
    def test_raises_connection_error_on_url_error(self, _):
        with pytest.raises(ConnectionError, match="Ollama unreachable"):
            _generate("prompt", "llama3.2")

    @patch("ai_enricher.urllib.request.urlopen")
    def test_returns_stripped_response(self, mock_urlopen):
        response_body = json.dumps({"response": "\n  answer \n"}).encode()
        mock_resp = MagicMock()
        mock_resp.read.return_value = response_body
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = _generate("prompt", "llama3.2")
        assert result == "answer"


# ══════════════════════════════════════════════════════════════════════════════
# enrich_records (async)
# ══════════════════════════════════════════════════════════════════════════════

class TestEnrichRecords:
    def _run(self, coro):
        return asyncio.run(coro)

    def test_returns_unchanged_when_no_records(self):
        result = self._run(enrich_records([], fields_to_fill=["category"]))
        assert result == []

    def test_returns_unchanged_when_no_fields(self):
        records = [{"title": "Chair"}]
        result = self._run(enrich_records(records, fields_to_fill=[]))
        assert result == records

    @patch("ai_enricher.ollama_is_running", return_value=False)
    def test_returns_original_records_when_ollama_down(self, _):
        records = [{"title": "Chair", "category": ""}]
        result = self._run(enrich_records(records, fields_to_fill=["category"]))
        # Returned unchanged — no enrichment attempted
        assert result == records

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_fills_empty_fields(self, mock_gen, mock_model, mock_running):
        mock_gen.return_value = json.dumps({"category": "Furniture"})
        records = [{"title": "Chair", "category": ""}]
        result = self._run(enrich_records(records, fields_to_fill=["category"]))
        assert result[0]["category"] == "Furniture"

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_does_not_overwrite_existing_values(self, mock_gen, mock_model, mock_running):
        mock_gen.return_value = json.dumps({"category": "Art"})
        records = [{"title": "Chair", "category": "Furniture"}]
        result = self._run(enrich_records(records, fields_to_fill=["category"]))
        # "Furniture" must NOT be overwritten
        assert result[0]["category"] == "Furniture"

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_complete_records_passthrough_without_llm_call(
        self, mock_gen, mock_model, mock_running
    ):
        records = [{"title": "Chair", "category": "Furniture"}]
        result = self._run(enrich_records(records, fields_to_fill=["category"]))
        # _generate should NOT be called because record is already complete
        mock_gen.assert_not_called()
        assert result[0]["category"] == "Furniture"

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_uses_specified_model(self, mock_gen, mock_model, mock_running):
        mock_gen.return_value = json.dumps({"category": "Art"})
        records = [{"title": "Statue", "category": ""}]
        self._run(enrich_records(records, fields_to_fill=["category"], model="mistral"))
        # _generate called with "mistral"
        called_model = mock_gen.call_args[0][1]
        assert called_model == "mistral"

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate", side_effect=Exception("GPU OOM"))
    def test_exception_in_generate_returns_original_record(
        self, mock_gen, mock_model, mock_running
    ):
        records = [{"title": "Chair", "category": ""}]
        result = self._run(enrich_records(records, fields_to_fill=["category"]))
        # Should not raise — returns original record unchanged
        assert result[0]["title"] == "Chair"
        assert result[0]["category"] == ""

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_multiple_records_all_enriched(self, mock_gen, mock_model, mock_running):
        mock_gen.side_effect = [
            json.dumps({"category": "Furniture"}),
            json.dumps({"category": "Lighting"}),
        ]
        records = [
            {"title": "Chair", "category": ""},
            {"title": "Lamp", "category": ""},
        ]
        result = self._run(enrich_records(records, fields_to_fill=["category"]))
        categories = {r["category"] for r in result}
        assert "Furniture" in categories
        assert "Lighting" in categories

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_mixed_complete_and_incomplete_records(
        self, mock_gen, mock_model, mock_running
    ):
        """Complete records return unchanged; only incomplete records go to LLM."""
        mock_gen.return_value = json.dumps({"category": "Art"})
        records = [
            {"title": "Chair", "category": "Furniture"},   # already complete
            {"title": "Statue", "category": ""},           # needs fill
        ]
        result = self._run(enrich_records(records, fields_to_fill=["category"]))
        result_by_title = {r["title"]: r for r in result}
        assert result_by_title["Chair"]["category"] == "Furniture"
        assert result_by_title["Statue"]["category"] == "Art"
        # _generate called exactly once (only for the incomplete record)
        assert mock_gen.call_count == 1


# ══════════════════════════════════════════════════════════════════════════════
# enrich_records_sync
# ══════════════════════════════════════════════════════════════════════════════

class TestEnrichRecordsSync:
    @patch("ai_enricher.ollama_is_running", return_value=False)
    def test_sync_wrapper_returns_same_records_when_ollama_down(self, _):
        records = [{"title": "Chair", "category": ""}]
        result = enrich_records_sync(records, fields_to_fill=["category"])
        assert result == records

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_sync_wrapper_delegates_to_async(self, mock_gen, mock_model, mock_running):
        mock_gen.return_value = json.dumps({"category": "Furniture"})
        records = [{"title": "Chair", "category": ""}]
        result = enrich_records_sync(records, fields_to_fill=["category"])
        assert result[0]["category"] == "Furniture"

    @patch("ai_enricher.ollama_is_running", return_value=True)
    @patch("ai_enricher.ollama_best_model", return_value="llama3.2")
    @patch("ai_enricher._generate")
    def test_sync_wrapper_passes_kwargs(self, mock_gen, mock_model, mock_running):
        mock_gen.return_value = json.dumps({"category": "Art"})
        records = [{"title": "Painting", "category": ""}]
        result = enrich_records_sync(
            records,
            fields_to_fill=["category"],
            model="mistral",
            context="Fine art auction platform",
        )
        called_model = mock_gen.call_args[0][1]
        assert called_model == "mistral"
