"""
cli.py - ScrapeForge command-line interface.

Commands:
  validate  - Validate a selector config JSON
  harvest   - Crawl listing pages and collect all item URLs
  extract   - Scrape all item detail pages
  export    - Export results to CSV / JSON
  enrich    - AI-fill missing fields using local Ollama (free)
  download  - Download images from a results CSV (bulk image fetcher)
  run       - Harvest + extract + export in one command (full pipeline)
  resume    - Resume an interrupted extraction
  status    - Show job status summary
  jobs      - List all jobs

Usage:
  python cli.py harvest --config configs/1stdibs.json --url "https://..." 
  python cli.py extract --job <job-id>
  python cli.py export  --job <job-id> --format csv
  python cli.py run     --config configs/1stdibs.json --url "https://..."
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table
from rich import print as rprint

from db import (
    DB_PATH, init_db, create_job, get_job, list_jobs,
    set_job_status, update_job_counts, count_links, JobStatus,
)
from config import load_config, config_summary, ScrapeConfig, FieldSelector
from harvester import harvest_links, _extract_links_from_page, _get_next_page_url
from extractor import extract_all, _extract_field
from exporter import export_csv, export_json, export_excel, generate_failed_report
from fetchers import fetch_page, FetchError

app = typer.Typer(
    name="scrapeforge",
    help="🕷️  ScrapeForge - Personal E-Commerce Scraper",
    rich_markup_mode="rich",
    pretty_exceptions_enable=False,
)
console = Console()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _resolve_output_dir(job_id: str) -> Path:
    return Path("data") / "jobs" / job_id


def _require_job(job_id: str, db_path: Path = DB_PATH) -> dict:
    init_db(db_path)
    row = get_job(job_id, db_path)
    if row is None:
        console.print(f"[red bold]Job not found: {job_id}")
        raise typer.Exit(1)
    return dict(row)


def _count_field_matches(page, fs: FieldSelector) -> int:
    """Count total CSS element matches across all selectors for a field."""
    total = 0
    for sel in fs.all_selectors:
        try:
            total += len(page.css(sel))
        except Exception:
            pass
    return total


def dry_run_selectors(url: str, cfg: ScrapeConfig, include_detail: bool = True) -> dict:
    """
    Fetch a single sample URL and test configured selectors without full crawl or DB writes.

    When include_detail is True, also tests detail selectors against the first harvested
    item link (or falls back to the input URL if no listing links matched).
    """
    listing_page = fetch_page(
        url,
        cfg.listing_fetcher,
        delay_min=cfg.delay_min,
        delay_max=cfg.delay_max,
        max_retries=0,
    )
    links = _extract_links_from_page(listing_page, cfg.listing, url)
    unique_links = list(dict.fromkeys(links))
    next_url = _get_next_page_url(listing_page, cfg.listing, url)

    report: dict = {
        "url": url,
        "domain": cfg.site_domain,
        "listing": {
            "item_link_selector": cfg.listing.item_link_selector,
            "match_count": len(unique_links),
            "sample_links": unique_links[:5],
            "next_page_selector": cfg.listing.next_page_selector,
            "next_page_url": next_url,
        },
        "detail_url": None,
        "detail_source": None,
        "detail": [],
    }

    if include_detail:
        if unique_links:
            detail_url = unique_links[0]
            detail_page = fetch_page(
                detail_url,
                cfg.fetcher,
                delay_min=cfg.delay_min,
                delay_max=cfg.delay_max,
                max_retries=0,
            )
            detail_source = "sample_item"
        else:
            detail_url = url
            detail_page = listing_page
            detail_source = "input_url_fallback"

        report["detail_url"] = detail_url
        report["detail_source"] = detail_source
        report["detail"] = [
            {
                "field": fs.field,
                "selectors": fs.all_selectors,
                "attribute": fs.attribute,
                "match_count": _count_field_matches(detail_page, fs),
                "value": _extract_field(detail_page, fs),
            }
            for fs in cfg.detail
        ]

    return report


def _render_dry_run_report(report: dict) -> None:
    """Render dry-run selector match results to the console."""
    console.rule(f"[bold cyan]Dry Run - {report['domain']} (single-URL selector test)")
    console.print(f"  Sample URL : {report['url']}")
    console.print("  [dim]No crawl, database writes, or output files were performed.[/dim]\n")

    listing = report["listing"]
    lt = Table(title="Listing Selectors", show_header=True, header_style="bold cyan")
    lt.add_column("Selector")
    lt.add_column("Matches", justify="right")
    lt.add_column("Sample / Result")

    sample_preview = ", ".join(listing["sample_links"][:3]) if listing["sample_links"] else "(none)"
    lt.add_row(listing["item_link_selector"], str(listing["match_count"]), sample_preview)
    if listing["next_page_selector"]:
        next_matches = "1" if listing["next_page_url"] else "0"
        lt.add_row(listing["next_page_selector"], next_matches, listing["next_page_url"] or "(none)")
    console.print(lt)

    if report["detail_url"] is not None:
        source_note = (
            "first harvested link"
            if report["detail_source"] == "sample_item"
            else "input URL (0 listing links matched)"
        )
        console.print(f"\n  Detail URL : {report['detail_url']} [dim]({source_note})[/dim]")
        dt = Table(title="Detail Selectors", show_header=True, header_style="bold cyan")
        dt.add_column("Field", style="cyan")
        dt.add_column("Selector(s)")
        dt.add_column("Attr")
        dt.add_column("Matches", justify="right")
        dt.add_column("Extracted Value")

        matched_fields = 0
        for row in report["detail"]:
            val = row["value"]
            if val:
                matched_fields += 1
            preview = (val[:77] + "...") if len(val) > 80 else (val or "(empty)")
            dt.add_row(
                row["field"],
                ", ".join(row["selectors"]),
                row["attribute"],
                str(row["match_count"]),
                preview,
            )
        console.print(dt)
        console.print(
            f"\n[bold green]OK Dry run complete:[/bold green] "
            f"{matched_fields}/{len(report['detail'])} detail fields extracted."
        )
    else:
        console.print(
            f"\n[bold green]OK Dry run complete:[/bold green] "
            f"{listing['match_count']} item link(s) matched."
        )


def _execute_dry_run(url: str, cfg: ScrapeConfig, include_detail: bool = True) -> None:
    """Run dry-run selector testing and exit 1 if fetching fails."""
    try:
        report = dry_run_selectors(url, cfg, include_detail=include_detail)
    except (FetchError, ValueError) as e:
        console.print(f"[red bold]Dry-run fetch failed: {e}")
        raise typer.Exit(1)
    _render_dry_run_report(report)


# ── Commands ──────────────────────────────────────────────────────────────────

@app.command()
def validate(
    config: Path = typer.Argument(..., help="Path to selector config JSON"),
):
    """
    [bold]Validate[/bold] a selector config JSON file against the schema.
    """
    try:
        cfg = load_config(config)
        summary = config_summary(cfg)
        t = Table(title=f"OK Valid config - {config.name}", show_header=False)
        t.add_column("Key", style="cyan")
        t.add_column("Value")
        for k, v in summary.items():
            t.add_row(k, str(v))
        console.print(t)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red bold]X Invalid config:[/red bold] {e}")
        raise typer.Exit(1)


@app.command()
def harvest(
    config: Path = typer.Argument(..., help="Path to selector config JSON"),
    url: str = typer.Option(..., "--url", "-u", help="Start URL (shop listing page)"),
    db: Path = typer.Option(DB_PATH, "--db", help="Override SQLite database path"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Test listing selectors on a single sample URL without full crawl or DB writes"),
):
    """
    [bold]Harvest[/bold] all item links from a shop listing page.
    Stores results in the database (status=PENDING). Prints job ID.
    """
    try:
        cfg = load_config(config)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red bold]Config error: {e}")
        raise typer.Exit(1)

    if dry_run:
        _execute_dry_run(url, cfg, include_detail=False)
        return

    init_db(db)

    job_id = create_job(url, str(config), str(_resolve_output_dir("__placeholder__")), db)
    output_dir = _resolve_output_dir(job_id)

    # Update output_dir now that we have job_id
    from db import get_conn
    with get_conn(db) as conn:
        conn.execute("UPDATE scrape_job SET output_dir = ? WHERE id = ?", (str(output_dir), job_id))

    set_job_status(job_id, JobStatus.RUNNING, db)
    console.print(f"[bold]Job ID:[/bold] [yellow]{job_id}")

    total = harvest_links(job_id, url, cfg, db)
    update_job_counts(job_id, db)

    if total == 0:
        set_job_status(job_id, JobStatus.FAILED, db)
        raise typer.Exit(1)

    set_job_status(job_id, JobStatus.PAUSED, db)  # Ready for extract
    console.print(f"\n[bold]Next step:[/bold]  python cli.py extract --job {job_id}")


@app.command()
def extract(
    job_id: str = typer.Argument(..., help="Job ID from the harvest command"),
    batch: int = typer.Option(100, "--batch", "-b", help="Links per async batch"),
    db: Path = typer.Option(DB_PATH, "--db", help="Override SQLite database path"),
):
    """
    [bold]Extract[/bold] item data from all pending URLs for a job.
    Streams results to JSONL as they arrive.
    """
    job = _require_job(job_id, db)
    cfg = load_config(job["config_file"])
    output_dir = Path(job["output_dir"])

    set_job_status(job_id, JobStatus.RUNNING, db)

    try:
        jsonl_path = extract_all(job_id, cfg, output_dir, db, batch_size=batch)
        generate_failed_report(job_id, output_dir, db)
        set_job_status(job_id, JobStatus.DONE, db)
        update_job_counts(job_id, db)
        console.print(f"\n[bold]Next step:[/bold]  python cli.py export --job {job_id}")
    except KeyboardInterrupt:
        set_job_status(job_id, JobStatus.PAUSED, db)
        console.print("\n[yellow]⏸  Paused. Resume with: python cli.py resume --job {job_id}")
        raise typer.Exit(0)


@app.command()
def export(
    job_id: str = typer.Argument(..., help="Job ID"),
    fmt: str = typer.Option("csv", "--format", "-f", help="Output format: csv | json | excel | all"),
    db: Path = typer.Option(DB_PATH, "--db", help="Override SQLite database path"),
):
    """
    [bold]Export[/bold] scraped results to CSV and/or JSON.
    """
    job = _require_job(job_id, db)
    cfg = load_config(job["config_file"])
    output_dir = Path(job["output_dir"])
    jsonl_path = output_dir / "results_buffer.jsonl"

    if fmt in ("csv", "both", "all"):
        csv_path = export_csv(job_id, cfg, output_dir, db, jsonl_path if jsonl_path.exists() else None)
        console.print(f"[green]CSV -> {csv_path}")

    if fmt in ("json", "both", "all"):
        json_path = export_json(job_id, cfg, output_dir, db, jsonl_path if jsonl_path.exists() else None)
        console.print(f"[green]JSON -> {json_path}")

    if fmt in ("excel", "all"):
        excel_path = export_excel(job_id, cfg, output_dir, db, jsonl_path if jsonl_path.exists() else None)
        console.print(f"[green]Excel -> {excel_path}")


@app.command()
def run(
    config: Path = typer.Argument(..., help="Path to selector config JSON"),
    url: str = typer.Option(..., "--url", "-u", help="Start URL"),
    fmt: str = typer.Option("csv", "--format", "-f", help="Output format: csv | json | excel | all"),
    batch: int = typer.Option(100, "--batch", "-b", help="Extraction batch size"),
    db: Path = typer.Option(DB_PATH, "--db", help="Override SQLite database path"),
    delay_min: Optional[float] = typer.Option(None, "--delay-min", help="Min polite delay (s). Overrides config value."),
    delay_max: Optional[float] = typer.Option(None, "--delay-max", help="Max polite delay (s). Overrides config value."),
    concurrency: Optional[int] = typer.Option(None, "--concurrency", "-c", help="Parallel workers. Overrides config value."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Test selectors on a single sample URL without full crawl or DB writes"),
):
    """
    [bold]Full pipeline[/bold]: harvest -> extract -> export in one command.
    """
    try:
        cfg = load_config(config)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red bold]Config error: {e}")
        raise typer.Exit(1)

    # Apply CLI overrides - these shadow the config-file values without
    # touching the JSON on disk.
    if delay_min is not None:
        cfg.delay_min = delay_min
    if delay_max is not None:
        cfg.delay_max = max(delay_max, cfg.delay_min)  # ensure min <= max
    if concurrency is not None:
        cfg.concurrency = max(1, concurrency)

    if dry_run:
        _execute_dry_run(url, cfg, include_detail=True)
        return

    # Step 1: Harvest
    typer.echo("")
    console.rule("[bold cyan]Step 1/3 - Link Harvest")
    init_db(db)

    console.print(
        f"  [dim]Rate: {cfg.delay_min}–{cfg.delay_max}s delay · {cfg.concurrency} workers[/dim]"
    )

    job_id = create_job(url, str(config), "", db)
    output_dir = _resolve_output_dir(job_id)
    from db import get_conn
    with get_conn(db) as conn:
        conn.execute("UPDATE scrape_job SET output_dir = ? WHERE id = ?", (str(output_dir), job_id))

    set_job_status(job_id, JobStatus.RUNNING, db)
    console.print(f"[bold]Job ID:[/bold] [yellow]{job_id}")

    total = harvest_links(job_id, url, cfg, db)
    if total == 0:
        set_job_status(job_id, JobStatus.FAILED, db)
        raise typer.Exit(1)

    # Step 2: Extract
    console.rule("[bold cyan]Step 2/3 - Item Extraction")
    try:
        jsonl_path = extract_all(job_id, cfg, output_dir, db, batch_size=batch)
    except KeyboardInterrupt:
        set_job_status(job_id, JobStatus.PAUSED, db)
        console.print(f"\n[yellow]⏸  Paused. Resume with: python cli.py resume --job {job_id}")
        raise typer.Exit(0)

    generate_failed_report(job_id, output_dir, db)
    set_job_status(job_id, JobStatus.DONE, db)
    update_job_counts(job_id, db)

    # Step 3: Export
    console.rule("[bold cyan]Step 3/3 - Export")
    if fmt in ("csv", "both", "all"):
        export_csv(job_id, cfg, output_dir, db, jsonl_path)
    if fmt in ("json", "both", "all"):
        export_json(job_id, cfg, output_dir, db, jsonl_path)
    if fmt in ("excel", "all"):
        export_excel(job_id, cfg, output_dir, db, jsonl_path)

    console.print(f"\n[bold green]OK All done! Results in: {output_dir}/")


@app.command()
def resume(
    job_id: str = typer.Argument(..., help="Job ID to resume"),
    batch: int = typer.Option(100, "--batch", "-b", help="Extraction batch size"),
    db: Path = typer.Option(DB_PATH, "--db", help="Override SQLite database path"),
):
    """
    [bold]Resume[/bold] an interrupted extraction job.
    Picks up exactly where it left off (only PENDING/RETRY links are processed).
    """
    job = _require_job(job_id, db)
    cfg = load_config(job["config_file"])
    output_dir = Path(job["output_dir"])

    counts = count_links(job_id, db)
    console.print(f"[cyan]Resuming job [yellow]{job_id[:8]}...")
    console.print(f"  Pending: {counts.get('pending', 0)}, Retry: {counts.get('retry', 0)}, Done: {counts.get('done', 0)}")

    set_job_status(job_id, JobStatus.RUNNING, db)
    try:
        jsonl_path = extract_all(job_id, cfg, output_dir, db, batch_size=batch)
        generate_failed_report(job_id, output_dir, db)
        set_job_status(job_id, JobStatus.DONE, db)
        update_job_counts(job_id, db)
        console.print("\n[bold]Export:[/bold]  python cli.py export --job {job_id}")
    except KeyboardInterrupt:
        set_job_status(job_id, JobStatus.PAUSED, db)
        console.print(f"\n[yellow]⏸  Paused again. Re-run: python cli.py resume --job {job_id}")
        raise typer.Exit(0)


@app.command()
def status(
    job_id: str = typer.Argument(..., help="Job ID"),
    db: Path = typer.Option(DB_PATH, "--db", help="Override SQLite database path"),
):
    """
    [bold]Status[/bold] of a specific job.
    """
    job = _require_job(job_id, db)
    counts = count_links(job_id, db)

    t = Table(title=f"Job {job_id[:8]}...", show_header=False)
    t.add_column("Field", style="cyan")
    t.add_column("Value")
    t.add_row("Job ID", job_id)
    t.add_row("Status", f"[bold]{job['status']}")
    t.add_row("Target URL", job["target_url"])
    t.add_row("Config", job["config_file"])
    t.add_row("Output", job["output_dir"] or "-")
    t.add_row("Created", job["created_at"])
    t.add_row("Updated", job["updated_at"])
    t.add_row("Total Links", str(counts.get("total", 0)))
    t.add_row("Done", f"[green]{counts.get('done', 0)}")
    t.add_row("Pending", f"[yellow]{counts.get('pending', 0)}")
    t.add_row("Retry", f"[blue]{counts.get('retry', 0)}")
    t.add_row("Failed", f"[red]{counts.get('failed', 0)}")
    console.print(t)


@app.command()
def jobs(
    db: Path = typer.Option(DB_PATH, "--db", help="Override SQLite database path"),
):
    """
    [bold]List[/bold] all scrape jobs.
    """
    init_db(db)
    rows = list_jobs(db)
    if not rows:
        console.print("[yellow]No jobs found.")
        return

    t = Table(title="All Jobs", show_header=True, header_style="bold cyan")
    t.add_column("ID (short)")
    t.add_column("Status")
    t.add_column("Domain")
    t.add_column("Done")
    t.add_column("Total")
    t.add_column("Created")

    for r in rows:
        status_color = {
            "DONE": "green", "RUNNING": "cyan", "PAUSED": "yellow",
            "FAILED": "red", "PENDING": "white",
        }.get(r["status"], "white")
        from urllib.parse import urlparse
        domain = urlparse(r["target_url"]).netloc or r["target_url"][:40]
        t.add_row(
            r["id"][:8] + "...",
            f"[{status_color}]{r['status']}",
            domain,
            str(r["done_count"]),
            str(r["total_links"]),
            r["created_at"][:19],
        )

    console.print(t)


@app.command()
def download(
    csv: Path = typer.Argument(..., help="Path to results CSV file"),
    img_col: str = typer.Option("image_urls", "--img-col", "-i",
                                help="Image URL column(s), comma-separated. URLs within a cell split on ';'"),
    out_dir: Path = typer.Option(Path("downloads"), "--out-dir", "-o",
                                 help="Output folder for downloaded images"),
    name_col: str = typer.Option("_url", "--name-col", "-n",
                                  help="Column used to name the item subfolder"),
    workers: int = typer.Option(8, "--workers", "-w", help="Parallel download threads"),
    no_dedup: bool = typer.Option(False, "--no-dedup", help="Disable MD5-based duplicate detection"),
):
    """
    [bold]Download images[/bold] referenced in a ScrapeForge results CSV.

    Images are saved to subfolders named after each item.
    Duplicate images (same MD5) are skipped unless --no-dedup is set.

    Example:
      python cli.py download data/jobs/xxx/results.csv --img-col image_urls --out-dir downloads/
    """
    if not csv.exists():
        console.print(f"[red bold]CSV not found: {csv}")
        raise typer.Exit(1)

    from downloader import download_images_from_csv
    download_images_from_csv(
        csv_path=csv,
        img_col=str(img_col),
        out_dir=out_dir,
        name_col=name_col,
        workers=workers,
        skip_duplicates=not no_dedup,
    )


@app.command()
def enrich(
    job_id: str = typer.Argument(..., help="Job ID whose results CSV to enrich"),
    fields: str = typer.Option(
        "category,material,condition,period",
        "--fields", "-F",
        help="Comma-separated list of fields to fill when empty",
    ),
    model: str = typer.Option("", "--model", "-m",
                              help="Ollama model to use. Auto-picks best if blank."),
    concurrency: int = typer.Option(3, "--concurrency", "-c",
                                    help="Parallel Ollama requests (keep <= 4 to avoid GPU OOM)"),
    context: str = typer.Option("", "--context",
                                help="Domain hint sent in every prompt, e.g. 'antique furniture'"),
    db: Path = typer.Option(DB_PATH, "--db", help="Database path"),
):
    """
    [bold]Enrich[/bold] a job's results CSV using local [cyan]Ollama[/cyan] (free, offline).

    Reads the existing results.csv, asks Ollama to fill any empty fields,
    and writes the enriched data back as results_enriched.csv.

    Ollama must be running:  ollama serve
    Pull a model first:      ollama pull llama3.2

    Examples:
      python cli.py enrich <job-id>
      python cli.py enrich <job-id> --fields "category,material" --model llama3.2
      python cli.py enrich <job-id> --context "vintage jewellery auction listings"
    """
    import pandas as pd
    from ai_enricher import enrich_records_sync, ollama_is_running, ollama_list_models, ollama_best_model

    job = _require_job(job_id, db)
    output_dir = Path(job["output_dir"])
    csv_path   = output_dir / "results.csv"

    if not csv_path.exists():
        console.print(f"[red bold]No results.csv found for job {job_id[:8]}...")
        console.print(f"  Expected: {csv_path}")
        console.print("  Run [bold]export[/bold] first.")
        raise typer.Exit(1)

    # Check Ollama
    if not ollama_is_running():
        console.print("[red bold]Ollama is not running!")
        console.print("  Start it:  [cyan]ollama serve")
        console.print("  Models:    [cyan]ollama pull llama3.2")
        raise typer.Exit(1)

    available = ollama_list_models()
    chosen_model = model.strip() or ollama_best_model()
    fields_list  = [f.strip() for f in fields.split(",") if f.strip()]

    console.rule("[bold cyan]-> AI Enrichment - Ollama")
    console.print(f"  Model   : [yellow]{chosen_model}")
    console.print(f"  Fields  : [cyan]{', '.join(fields_list)}")
    console.print(f"  Workers : {concurrency}")
    if context:
        console.print(f"  Context : [dim]{context}")
    console.print()

    # Load CSV
    df = pd.read_csv(csv_path, dtype=str).fillna("")
    console.print(f"  Loaded [bold]{len(df)}[/bold] records from {csv_path.name}")

    # Only process rows that have at least one empty target field
    records = df.to_dict(orient="records")
    needs_work = sum(1 for r in records if any(not str(r.get(f, "")).strip() for f in fields_list))
    console.print(f"  Need enrichment: [bold]{needs_work}[/bold] records")

    if needs_work == 0:
        console.print("[green]  All specified fields already populated - nothing to do.")
        raise typer.Exit(0)

    # Run enrichment
    enriched = enrich_records_sync(
        records,
        fields_to_fill=fields_list,
        model=chosen_model,
        concurrency=concurrency,
        context=context,
    )

    # Save enriched CSV
    out_path = output_dir / "results_enriched.csv"
    import pandas as _pd
    _pd.DataFrame(enriched).to_csv(out_path, index=False, encoding="utf-8-sig")

    # Stats
    filled = sum(
        1 for orig, new in zip(records, enriched)
        if any(not str(orig.get(f, "")).strip() and str(new.get(f, "")).strip() for f in fields_list)
    )
    console.print(f"\n[bold green]OK Enrichment complete!")
    console.print(f"  Fields filled in  : [bold]{filled}[/bold] items improved")
    console.print(f"  Saved to          : [cyan]{out_path}")


@app.command()
def logs(
    lines: int = typer.Option(50, "--lines", "-n", help="Number of recent lines to show"),
    follow: bool = typer.Option(False, "--follow", "-f", help="Stream log in real-time (Ctrl+C to stop)"),
    errors_only: bool = typer.Option(False, "--errors", "-e", help="Show errors/warnings log only"),
    events: bool = typer.Option(False, "--events", help="Show structured events (events.jsonl)"),
):
    """
    [bold]View logs[/bold] - show recent processing logs, errors, or structured events.

    Examples:
      python cli.py logs                  # Last 50 lines of main log
      python cli.py logs -n 100           # Last 100 lines
      python cli.py logs --follow         # Stream live (like tail -f)
      python cli.py logs --errors         # Errors and warnings only
      python cli.py logs --events         # Structured JSON events
    """
    import time
    from logger import LOG_DIR, MAIN_LOG, ERROR_LOG, EVENTS_JSONL

    if events:
        path = EVENTS_JSONL
        label = "EVENTS (events.jsonl)"
    elif errors_only:
        path = ERROR_LOG
        label = "ERRORS (scrapeforge_errors.log)"
    else:
        path = MAIN_LOG
        label = "MAIN LOG (scrapeforge.log)"

    if not path.exists():
        console.print(f"[yellow]No log file yet at {path}")
        console.print("[dim]Run a scraping command to generate logs.")
        return

    console.rule(f"[bold cyan]{label}")

    if events:
        # Parse and pretty-print JSON events
        with open(path, encoding="utf-8") as f:
            all_lines = f.readlines()
        for line in all_lines[-lines:]:
            try:
                import json as _json
                ev = _json.loads(line)
                event_type = ev.get("event", "?")
                ts = ev.get("ts", "")[:19]
                rest = {k: v for k, v in ev.items() if k not in ("event", "ts")}
                color = {
                    "ITEM_DONE": "green", "ITEM_FAILED": "red", "ITEM_RETRY": "yellow",
                    "HARVEST_DONE": "cyan", "HARVEST_FAILED": "red", "EXTRACT_DONE": "cyan",
                    "FETCH_FAILED": "red", "FETCH_RETRY": "yellow",
                }.get(event_type, "white")
                console.print(f"[dim]{ts}[/dim]  [{color}]{event_type:<20}[/{color}]  {rest}")
            except Exception:
                console.print(line.rstrip())
    else:
        # Plain log file
        with open(path, encoding="utf-8") as f:
            all_lines = f.readlines()
        for line in all_lines[-lines:]:
            line = line.rstrip()
            if "| ERROR" in line or "| CRITICAL" in line:
                console.print(f"[red]{line}")
            elif "| WARNING" in line:
                console.print(f"[yellow]{line}")
            elif "| INFO" in line:
                console.print(f"[green]{line}")
            else:
                console.print(f"[dim]{line}")

    if follow:
        console.print("\n[dim italic]--- Streaming live (Ctrl+C to stop) ---")
        try:
            with open(path, encoding="utf-8") as f:
                f.seek(0, 2)  # Seek to end
                while True:
                    line = f.readline()
                    if line:
                        line = line.rstrip()
                        if "ERROR" in line or "FAILED" in line:
                            console.print(f"[red]{line}")
                        elif "WARNING" in line or "RETRY" in line:
                            console.print(f"[yellow]{line}")
                        else:
                            console.print(line)
                    else:
                        time.sleep(0.3)
        except KeyboardInterrupt:
            console.print("\n[dim]Stopped.")


if __name__ == "__main__":
    app()
