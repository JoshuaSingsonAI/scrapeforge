# 🕷️ ScrapeForge

> Personal e-commerce scraper powered by [Scrapling](https://github.com/D4Vinci/Scrapling).  
> Supports 1stdibs, eBay, Chairish, Shopify, and any e-commerce site.  
> Visual element selection via Chrome Extension → structured CSV/JSON output.  
> Free local AI enrichment via Ollama — no API keys, no cost, no data leaving your machine.

---

## Quick Start

```powershell
# 1. Install dependencies
pip install -r requirements.txt
scrapling install        # Downloads Playwright/Chromium + fingerprint tools

# 2. Copy env template
copy .env.example .env

# 3. Validate a config
python cli.py validate configs/1stdibs.json

# 4. Full pipeline (harvest → extract → export)
python cli.py run configs/1stdibs.json --url "https://www.1stdibs.com/dealers/vn-vintage-and-modern/shop/"

# 5. Or step by step:
python cli.py harvest configs/1stdibs.json --url "https://..."
python cli.py extract <job-id>
python cli.py export  <job-id> --format csv

# 6. Streamlit dashboard (recommended)
streamlit run ui.py
```

---

## File Structure

```
scrapeforge/
├── cli.py                  ← Main entry point (all commands)
├── ui.py                   ← Streamlit dashboard (job launcher, monitor, config builder)
├── db.py                   ← SQLite database layer
├── config.py               ← Selector config loader + validation
├── logger.py               ← Structured logging (console + rotating file + events.jsonl)
├── fetchers.py             ← StaticFetcher / StealthyFetcher / DynamicFetcher wrappers
├── harvester.py            ← Link collection (pagination + infinite scroll)
├── extractor.py            ← Async item detail extractor
├── exporter.py             ← CSV / JSON / Excel export
├── downloader.py           ← Concurrent image downloader with MD5 deduplication
├── ai_enricher.py          ← Free local AI field enrichment via Ollama
├── selector_schema.json    ← JSON Schema for config validation
├── configs/
│   ├── 1stdibs.json            ← Ready-to-use 1stdibs config
│   ├── ebay.json               ← Ready-to-use eBay config
│   ├── chairish.json           ← Ready-to-use Chairish config
│   ├── shopify_generic.json
│   ├── woocommerce_generic.json
│   └── bigcommerce_generic.json
├── extension/              ← Chrome Extension (visual element picker)
├── tests/                  ← pytest unit + integration tests (235 tests)
├── data/
│   ├── scrapeforge.db      ← SQLite checkpoint database (auto-created)
│   └── jobs/<job-id>/
│       ├── results.csv
│       ├── results.xlsx
│       ├── results.json
│       ├── results_enriched.csv    ← AI-enriched output (after enrich command)
│       ├── results_buffer.jsonl
│       ├── failed_items.csv
│       └── images/                 ← Downloaded images (after download command)
├── logs/
│   ├── scrapeforge.log     ← Main rotating log
│   ├── scrapeforge_errors.log
│   └── events.jsonl        ← Structured per-item events
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── requirements-dev.txt    ← pytest + coverage (dev only)
```

---

## CLI Reference

| Command | Description |
|---|---|
| `validate <config>` | Check a config file against the schema |
| `harvest <config> --url <url>` | Collect all item URLs from a shop listing page |
| `extract <job-id>` | Scrape all item detail pages |
| `export <job-id> [--format csv\|json\|excel\|all]` | Export results to file(s) |
| `run <config> --url <url>` | Full pipeline: harvest → extract → export in one command |
| `resume <job-id>` | Resume an interrupted extraction job |
| `status <job-id>` | Show job stats (links done/pending/failed) |
| `jobs` | List all scrape jobs |
| `download <results.csv> [--img-col <col>] [--out-dir <dir>] [--workers N]` | Bulk-download images from a results CSV |
| `enrich <job-id> [--fields cat,material] [--model llama3.2]` | AI-fill empty fields using local Ollama (free) |
| `logs [--events] [--errors] [-n 100] [--follow]` | View/stream log files |

---

## Selector Configs

Each site needs a `.json` config file specifying:

- **listing**: How to find item links + how to paginate or infinite-scroll
- **detail**: Which fields to extract from each item page

See `configs/1stdibs.json` for a complete example.  
Use the **Chrome Extension** (`extension/`) to generate configs visually.

### Fetcher Types

| `fetcher` value | When to use |
|---|---|
| `static` | Simple HTML sites (no JS required) |
| `stealthy` | Sites with basic anti-bot (eBay, Shopify, Chairish) |
| `dynamic` | JS-heavy sites, infinite scroll (1stdibs) |

---

## AI Enrichment (Free, Local)

ScrapeForge can fill missing/empty fields in your scraped data using a local [Ollama](https://ollama.ai) LLM — no API keys, no cost, no data leaves your machine.

```powershell
# Start Ollama (one-time setup)
ollama serve
ollama pull llama3.2

# Enrich a completed job
python cli.py enrich <job-id> --fields "category,material,condition,period"

# With domain context for better accuracy
python cli.py enrich <job-id> --fields "category,material" --context "antique furniture listings"
```

Enriched output is saved to `results_enriched.csv`. Original values are **never overwritten**.

---

## Image Downloader

```powershell
# Download all images from a results CSV
python cli.py download data/jobs/<job-id>/results.csv ^
    --img-col image_urls ^
    --out-dir downloads/ ^
    --workers 16
```

Images are saved to per-item subfolders. MD5 deduplication prevents downloading identical images. Also available via the **🖼️ Downloads** tab in the Streamlit dashboard.

---

## Chrome Extension

Load `extension/` as an unpacked extension in Chrome:

1. Open `chrome://extensions`
2. Enable **Developer mode**
3. Click **Load unpacked** → select `extension/` folder
4. Navigate to any shop → click the 🕷️ icon → start tagging fields
5. Click **⬇ Export Config JSON** → save to `configs/`

**Workflow:**

- On the **listing page**: hover over item links → click → **Set as Listing Selector**
- On an **item detail page**: hover over title/price/images → click → name the field → **Save**

---

## Docker

```powershell
# Build image
docker compose build

# Run full pipeline
docker compose run scrapeforge run configs/1stdibs.json --url "https://..."

# Results appear in ./data/jobs/<job-id>/
```

---

## Output

Every scrape job produces:

| File | Contents |
|---|---|
| `results.csv` | One row per item, one column per field (UTF-8 BOM for Excel) |
| `results.xlsx` | Excel workbook |
| `results.json` | Full JSON array |
| `results_enriched.csv` | AI-enriched version (after `enrich` command) |
| `results_buffer.jsonl` | Streaming line-by-line JSON (written in real-time) |
| `failed_items.csv` | URLs that failed after max retries + error messages |
| `images/` | Downloaded images in per-item subfolders (after `download` command) |

---

## Testing

```powershell
# Install dev dependencies
pip install -r requirements-dev.txt

# Run all tests (235 tests)
python -m pytest -v

# With coverage
python -m pytest --cov=. --cov-report=term-missing
```

---

## Compliance Note

This tool is for **personal use only**. Always check a site's `robots.txt` and Terms of Service before scraping. Use conservative rate limits (`delay_min >= 1.0`) to avoid overloading servers.
