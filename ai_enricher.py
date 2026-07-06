"""
ai_enricher.py - Free local AI enrichment for ScrapeForge (Ollama only)

Fills missing / empty fields in already-scraped records using a local
Ollama LLM. Nothing leaves your machine. No API keys. No cost.

Prerequisites:
    * Ollama installed and running:  ollama serve
    * At least one model pulled:     ollama pull llama3.2

Usage (programmatic):
    from ai_enricher import enrich_records_sync
    enriched = enrich_records_sync(
        records,                         # list[dict] from exporter
        fields_to_fill=["category", "material", "condition"],
        model="llama3.2",               # any local ollama model
        concurrency=4,                   # parallel goroutines
        context="Antique furniture listings from 1stdibs.com",
    )

Usage (CLI test):
    python ai_enricher.py
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.error
import urllib.request
import base64
from typing import Any

from logger import get_logger, log_event

log = get_logger(__name__)

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")


# ── Ollama helpers ────────────────────────────────────────────────────────────

def ollama_is_running() -> bool:
    try:
        urllib.request.urlopen(f"{OLLAMA_BASE_URL}/api/tags", timeout=2)
        return True
    except Exception:
        return False


def ollama_list_models() -> list[str]:
    try:
        resp = urllib.request.urlopen(f"{OLLAMA_BASE_URL}/api/tags", timeout=4)
        data = json.loads(resp.read())
        return [m["name"] for m in data.get("models", [])]
    except Exception:
        return []


def ollama_best_model() -> str:
    """Pick the best available model, preferring smaller/faster ones for enrichment."""
    available = ollama_list_models()
    preferred = [
        "llama3.2:3b", "llama3.2", "llama3:8b", "llama3",
        "mistral", "mistral:7b", "phi3", "phi3:mini",
        "gemma2:2b", "gemma2", "qwen2.5:3b",
    ]
    for p in preferred:
        for m in available:
            if m == p or m.startswith(p + ":") or m.startswith(p.split(":")[0] + ":"):
                return m
    return available[0] if available else OLLAMA_DEFAULT_MODEL


def _generate(prompt: str, model: str, images: list[str] | None = None, timeout: int = 150) -> str:
    """Blocking HTTP call to Ollama /api/generate, with optional base64 images."""
    payload = {
        "model":   model,
        "prompt":  prompt,
        "stream":  False,
        "options": {"temperature": 0.05, "top_p": 0.9, "num_predict": 256},
    }
    if images:
        payload["images"] = images

    req = urllib.request.Request(
        f"{OLLAMA_BASE_URL}/api/generate",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read()).get("response", "").strip()
    except urllib.error.URLError as e:
        raise ConnectionError(f"Ollama unreachable at {OLLAMA_BASE_URL}: {e}") from e


def _supports_vision(model: str) -> bool:
    """Check if the selected model is known to support image inputs."""
    v_models = ["vision", "llava", "moondream", "minicpm-v", "bakllava", "mllama"]
    return any(v in model.lower() for v in v_models)

def _get_base64_image(url: str) -> str | None:
    """Fetch an image URL in-memory and return its base64 string."""
    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) ScrapeForge'}
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = resp.read()
            return base64.b64encode(data).decode('utf-8')
    except Exception as e:
        log.warning("Failed to fetch image for vision AI: %s | %s", url, e)
        return None

# ── Prompt construction ───────────────────────────────────────────────────────

def _build_prompt(record: dict, fields_to_fill: list[str], context: str, use_vision: bool) -> str:
    """Return an extraction prompt, or empty string if nothing to fill."""
    missing = [f for f in fields_to_fill if not str(record.get(f, "")).strip()]
    if not missing:
        return ""

    # Show up to 12 populated fields as context
    populated = {k: str(v)[:300] for k, v in record.items()
                 if str(v).strip() and k not in missing}
    context_lines = "\n".join(f"  {k}: {v}" for k, v in list(populated.items())[:12])
    fields_json   = ", ".join(f'"{f}"' for f in missing)

    ctx = f"\nDomain context: {context}\n" if context else ""
    vision_hint = " Also look at the provided product image to determine any missing fields." if use_vision else ""
    return f"""You are a structured product data extraction assistant.{ctx}{vision_hint}
Given this product listing:
{context_lines}

Fill in ONLY these missing fields: [{fields_json}]

Rules:
- Return a single valid JSON object with exactly those field names as keys.
- Set a field to null if you genuinely cannot determine it from the data above.
- Never invent data. Only use what is clearly implied.
- Values must be concise (under 80 chars).
- Output JSON only - no explanation, no markdown fences.

JSON:"""


def _parse_response(raw: str, fields: list[str]) -> dict[str, str | None]:
    """Robustly parse JSON from LLM output, stripping code fences if present."""
    text = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    start, end = text.find("{"), text.rfind("}") + 1
    if start >= 0 and end > start:
        text = text[start:end]
    try:
        parsed = json.loads(text)
        return {
            f: str(parsed[f]).strip() if parsed.get(f) and parsed[f] != "null" else None
            for f in fields
        }
    except Exception:
        log.warning("Could not parse LLM JSON: %.120s", raw)
        return {f: None for f in fields}


# ── Core async enrichment ─────────────────────────────────────────────────────

async def _enrich_one(
    record: dict,
    fields: list[str],
    model: str,
    context: str,
    sem: asyncio.Semaphore,
    delay: float,
) -> tuple[dict, int]:
    """Enrich one record. Returns (enriched_record, n_fields_filled)."""
    
    use_vision = _supports_vision(model)
    prompt = _build_prompt(record, fields, context, use_vision)
    if not prompt:
        return record, 0

    images_b64 = []
    if use_vision:
        img_cols = [c for c in record.keys() if 'image' in c.lower() or 'img' in c.lower() or 'src' in c.lower()]
        if img_cols:
            first_url_str = record.get(img_cols[0], "")
            first_url = str(first_url_str).split(';')[0].strip()
            if first_url.startswith('http'):
                b64 = _get_base64_image(first_url)
                if b64:
                    images_b64.append(b64)

    async with sem:
        loop = asyncio.get_event_loop()
        try:
            raw = await loop.run_in_executor(None, _generate, prompt, model, images_b64, 150)
            extracted = _parse_response(raw, fields)

            enriched = dict(record)
            filled = 0
            for field, value in extracted.items():
                if value and not str(enriched.get(field, "")).strip():
                    enriched[field] = value
                    filled += 1

            url = record.get("url", record.get("item_url", "?"))
            log.debug("ENRICH OK | filled=%d | %s", filled, url)
            log_event("ENRICH_ITEM", url=url, filled=filled)

            await asyncio.sleep(delay)
            return enriched, filled

        except Exception as exc:
            url = record.get("url", record.get("item_url", "?"))
            log.warning("ENRICH FAIL | %s | %s", url, exc)
            log_event("ENRICH_FAIL", url=url, reason=str(exc)[:120])
            await asyncio.sleep(delay)
            return record, 0


async def enrich_records(
    records: list[dict],
    fields_to_fill: list[str],
    *,
    model: str | None = None,
    concurrency: int = 3,
    context: str = "",
    inter_request_delay: float = 0.2,
) -> list[dict]:
    """
    Enrich a list of scraped records using local Ollama.

    Args:
        records:               Scraped data dicts (from exporter or DB).
        fields_to_fill:        Fields to attempt filling if currently empty.
        model:                 Ollama model name. Auto-picks best available if None.
        concurrency:           Max concurrent Ollama requests (keep <= 4 to avoid OOM).
        context:               Domain hint prepended to every prompt.
        inter_request_delay:   Seconds between requests per worker (GPU breathing room).

    Returns:
        Same list with empty fields filled where Ollama could determine values.
        Records where all fields were already populated are returned unchanged.
    """
    if not records or not fields_to_fill:
        return records

    if not ollama_is_running():
        log.error(
            "Ollama is not running. Start it with: ollama serve\n"
            "  Then pull a model: ollama pull llama3.2"
        )
        return records

    chosen_model = model or ollama_best_model()

    needs_work = [r for r in records
                  if any(not str(r.get(f, "")).strip() for f in fields_to_fill)]
    complete   = [r for r in records if r not in needs_work]

    log.info(
        "ENRICH START | model=%s | total=%d | need_fill=%d | fields=[%s]",
        chosen_model, len(records), len(needs_work), ", ".join(fields_to_fill),
    )
    log_event("ENRICH_START", model=chosen_model, total=len(records),
              need_fill=len(needs_work), fields=fields_to_fill)

    sem = asyncio.Semaphore(concurrency)
    t0  = time.perf_counter()

    results = await asyncio.gather(*[
        _enrich_one(r, fields_to_fill, chosen_model, context, sem, inter_request_delay)
        for r in needs_work
    ])

    enriched_records = [r for r, _ in results]
    total_fields_filled = sum(n for _, n in results)
    items_improved = sum(1 for _, n in results if n > 0)
    elapsed = time.perf_counter() - t0

    log.info(
        "ENRICH DONE | model=%s | items=%d/%d improved | fields_filled=%d | %.1fs",
        chosen_model, items_improved, len(needs_work), total_fields_filled, elapsed,
    )
    log_event("ENRICH_DONE", model=chosen_model, items_improved=items_improved,
              fields_filled=total_fields_filled, elapsed_s=round(elapsed, 1))

    return enriched_records + complete


def enrich_records_sync(records: list[dict], fields_to_fill: list[str], **kw: Any) -> list[dict]:
    """Synchronous wrapper - use this from non-async code or CLI."""
    return asyncio.run(enrich_records(records, fields_to_fill, **kw))


# ── CLI self-test ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    print("=" * 56)
    print("  ScrapeForge AI Enricher - Ollama Self-Test")
    print("=" * 56)

    running = ollama_is_running()
    models  = ollama_list_models()

    print(f"\n  Ollama service : {'OK running' if running else 'X NOT running'} ({OLLAMA_BASE_URL})")
    print(f"  Pulled models  : {models if models else '(none)'}")

    if not running:
        print("\n  ► To start Ollama:    ollama serve")
        print("  ► To pull a model:    ollama pull llama3.2")
        sys.exit(1)

    best = ollama_best_model()
    print(f"  Selected model : {best}\n")

    test_records = [
        {
            "title": "Antique Victorian Mahogany Writing Desk, circa 1880",
            "price": "$1,250",
            "description": (
                "Exquisite Victorian writing desk with leather-inlaid top, three "
                "drawers with brass pulls, turned legs. Some age-appropriate patina. "
                "48W x 30D x 31H inches."
            ),
            "url": "https://example.com/desk-1",
            # Fields to fill:
            "category": "",
            "material": "",
            "period":   "",
            "condition": "",
        },
        {
            "title": "Mid-Century Eames-Style Lounge Chair + Ottoman",
            "price": "$895",
            "description": (
                "Black leather with walnut veneer shell. Very good condition, "
                "minor scuffs to leather. Original labels present."
            ),
            "url": "https://example.com/chair-1",
            "category": "",
            "material": "",
            "period":   "",
            "condition": "",
        },
    ]

    fields = ["category", "material", "period", "condition"]
    print(f"  Test records   : {len(test_records)}")
    print(f"  Fields to fill : {fields}\n")
    print("-" * 56)

    t0 = time.perf_counter()
    enriched = enrich_records_sync(
        test_records,
        fields_to_fill=fields,
        model=best,
        concurrency=2,
        context="Antique and vintage furniture listings from an auction platform.",
    )
    elapsed = time.perf_counter() - t0

    print(f"\n  Done in {elapsed:.1f}s\n")
    print("=" * 56)
    for i, rec in enumerate(enriched):
        print(f"\n  [{i+1}] {rec['title']}")
        for f in fields:
            val = rec.get(f, "")
            icon = "OK" if val else "X"
            print(f"      {icon} {f:<12}: {val or '(empty)'}")

    print()
