"""
exporter.py — Converts JSONL buffer or DB results to CSV (and optionally JSON).

Features:
  - Unified column order: _url first, then all configured fields, then any extras
  - UTF-8 BOM for Excel compatibility
  - Missing fields → empty string (never crashes on schema mismatch)
  - Summary report printed to console
"""

from __future__ import annotations

import json
from pathlib import Path

import orjson
import pandas as pd
from rich.console import Console
from rich.table import Table

from config import ScrapeConfig
from db import DB_PATH, get_all_results

console = Console()


def _load_jsonl(jsonl_path: Path) -> list[dict]:
    """Load all records from a JSONL file."""
    records = []
    with open(jsonl_path, "rb") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    records.append(orjson.loads(line))
                except Exception:
                    pass
    return records


def _build_dataframe(records: list[dict], cfg: ScrapeConfig) -> pd.DataFrame:
    """
    Convert raw record list to a well-ordered DataFrame.
    Column order: _url, then fields in selector order, then any unexpected extras.
    Configured fields always appear — even if no record contained that field.
    """
    if not records:
        return pd.DataFrame()

    df = pd.DataFrame(records)

    # Build desired column order: always include all configured fields,
    # even if they are absent from every record (reindex creates them as NaN → "").
    ordered_cols = ["_url"] + cfg.detail_fields
    extra_cols = [c for c in df.columns if c not in ordered_cols]
    final_cols = ordered_cols + extra_cols   # reindex will add missing cols as NaN

    df = df.reindex(columns=final_cols).fillna("")
    return df


def export_csv(
    job_id: str,
    cfg: ScrapeConfig,
    output_dir: Path,
    db_path: Path = DB_PATH,
    jsonl_path: Path | None = None,
) -> Path:
    """
    Export all scraped results for a job to a CSV file.

    Prefers loading from the JSONL streaming buffer if available (faster).
    Falls back to reading from the SQLite DB.

    Returns the path to the exported CSV.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "results.csv"

    # Load records
    if jsonl_path and jsonl_path.exists():
        records = _load_jsonl(jsonl_path)
        console.print(f"[cyan]Loading {len(records)} records from JSONL buffer…")
    else:
        rows = get_all_results(job_id, db_path)
        records = []
        for row in rows:
            try:
                rec = orjson.loads(row["raw_json"])
                if "_url" not in rec:
                    rec["_url"] = row["url"]
                records.append(rec)
            except Exception:
                pass
        console.print(f"[cyan]Loading {len(records)} records from SQLite…")

    if not records:
        console.print("[red bold]No records to export.")
        return csv_path

    df = _build_dataframe(records, cfg)

    # Write CSV with UTF-8 BOM (Excel-friendly)
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")

    # Print summary
    _print_export_summary(df, csv_path)
    return csv_path


def export_json(
    job_id: str,
    cfg: ScrapeConfig,
    output_dir: Path,
    db_path: Path = DB_PATH,
    jsonl_path: Path | None = None,
) -> Path:
    """Export results as a pretty JSON array."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "results.json"

    rows = get_all_results(job_id, db_path)
    records = [orjson.loads(r["raw_json"]) for r in rows]

    with open(json_path, "wb") as fh:
        fh.write(orjson.dumps(records, option=orjson.OPT_INDENT_2))

    console.print(f"[green]OK JSON exported -> {json_path} ({len(records)} items)")
    return json_path


def export_excel(
    job_id: str,
    cfg: ScrapeConfig,
    output_dir: Path,
    db_path: Path = DB_PATH,
    jsonl_path: Path | None = None,
) -> Path:
    """Export results as an Excel workbook (.xlsx)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    excel_path = output_dir / "results.xlsx"

    # Load records
    if jsonl_path and jsonl_path.exists():
        records = _load_jsonl(jsonl_path)
    else:
        rows = get_all_results(job_id, db_path)
        records = []
        for row in rows:
            try:
                rec = orjson.loads(row["raw_json"])
                if "_url" not in rec:
                    rec["_url"] = row["url"]
                records.append(rec)
            except Exception:
                pass
                
    if not records:
        console.print("[red bold]No records to export to Excel.")
        return excel_path

    df = _build_dataframe(records, cfg)
    df.to_excel(excel_path, index=False)

    console.print(f"[green]OK Excel exported -> {excel_path} ({len(records)} items)")
    return excel_path

def _print_export_summary(df: pd.DataFrame, csv_path: Path) -> None:
    """Print a rich summary table of export quality metrics."""
    total = len(df)
    if total == 0:
        return

    t = Table(title="Export Summary", show_header=True, header_style="bold cyan")
    t.add_column("Column")
    t.add_column("Filled")
    t.add_column("Missing")
    t.add_column("Fill %", style="bold")

    for col in df.columns:
        filled = int((df[col] != "").sum())
        missing = total - filled
        pct = f"{filled / total * 100:.1f}%"
        color = "green" if filled / total >= 0.95 else ("yellow" if filled / total >= 0.80 else "red")
        t.add_row(col, str(filled), str(missing), f"[{color}]{pct}[/{color}]")

    console.print(t)
    console.print(f"[bold green]OK CSV exported -> {csv_path}  ({total} rows, {len(df.columns)} columns)")


def generate_failed_report(job_id: str, output_dir: Path, db_path: Path = DB_PATH) -> Path:
    """Write a CSV of all failed links and their error messages."""
    from db import get_conn
    report_path = output_dir / "failed_items.csv"
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT url, retry_count, error_msg FROM scrape_link WHERE job_id = ? AND status = 'FAILED'",
            (job_id,),
        ).fetchall()

    if rows:
        df = pd.DataFrame([dict(r) for r in rows])
        df.to_csv(report_path, index=False, encoding="utf-8-sig")
        console.print(f"[yellow]WARNING {len(rows)} failed items -> {report_path}")
    else:
        console.print("[green]No failed items — clean run!")

    return report_path
