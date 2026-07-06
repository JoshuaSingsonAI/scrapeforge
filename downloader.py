"""
downloader.py - Image downloader utility for ScrapeForge.

After a scrape job produces a CSV with image URLs, this utility downloads
all images to a local folder, organized by item.

Features:
  - Reads image URL columns from the results CSV
  - Downloads images concurrently (configurable workers)
  - Detects and skips duplicate images via MD5 hash
  - Sanitizes filenames from item title or URL slug
  - Saves a download report CSV (success/fail per image)
  - Supports multiple image URL columns (semicolon-separated values)

Usage (CLI):
  python downloader.py results.csv --img-col image_urls --out-dir downloads/
  python downloader.py results.csv --img-col "img1;img2" --out-dir downloads/

Usage (from Python):
  from downloader import download_images_from_csv
  download_images_from_csv("data/jobs/xxx/results.csv", img_col="image_urls")
"""

from __future__ import annotations

import hashlib
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
from rich.console import Console
from rich.progress import Progress, TextColumn, BarColumn, MofNCompleteColumn

console = Console()


def _sanitize_filename(name: str, max_len: int = 60) -> str:
    """Turn any string into a safe filename."""
    name = re.sub(r'[^\w\s-]', '', str(name)).strip()
    name = re.sub(r'[\s]+', '_', name)
    return name[:max_len] or "item"


def _url_ext(url: str) -> str:
    """Extract file extension from URL, default to .jpg."""
    path = urlparse(url).path
    ext = Path(path).suffix.lower()
    return ext if ext in {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.avif', '.svg'} else '.jpg'


def _md5_of_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            h.update(chunk)
    return h.hexdigest()


def _download_one(url: str, dest_path: Path) -> tuple[str, str, str]:
    """
    Download a single image URL to dest_path.
    Returns (url, status, message).
    Status: 'ok' | 'skip_dup' | 'error'
    """
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'image/avif,image/webp,image/apng,*/*;q=0.8',
        }
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()

        if not data:
            return url, 'error', 'Empty response'

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        return url, 'ok', str(dest_path)
    except Exception as e:
        return url, 'error', str(e)[:200]


def download_images_from_csv(
    csv_path: str | Path,
    img_col: str = "image_urls",
    out_dir: str | Path = "downloads",
    name_col: str = "_url",
    workers: int = 8,
    skip_duplicates: bool = True,
) -> Path:
    """
    Download all images referenced in a ScrapeForge results CSV.

    Args:
        csv_path:        Path to results.csv
        img_col:         Column name(s) containing image URLs.
                         Multiple columns separated by comma: "img_main,img_extra"
                         URLs within one cell separated by semicolons.
        out_dir:         Folder to save images into.
        name_col:        Column to derive subfolder/filename from (default: _url slug).
        workers:         Number of parallel download threads.
        skip_duplicates: Skip files with identical MD5 (already downloaded).

    Returns:
        Path to the download report CSV.
    """
    csv_path = Path(csv_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(csv_path, encoding='utf-8-sig', dtype=str).fillna('')
    img_cols = [c.strip() for c in img_col.split(',')]

    # Collect all (item_slug, url) pairs
    tasks: list[tuple[str, str]] = []
    for _, row in df.iterrows():
        slug = _sanitize_filename(row.get(name_col, '') or str(row.name))
        for col in img_cols:
            if col not in row:
                continue
            urls = [u.strip() for u in str(row[col]).split(';') if u.strip().startswith('http')]
            for i, url in enumerate(urls):
                filename = f"{slug}_{i+1}{_url_ext(url)}"
                dest = out_dir / slug / filename
                tasks.append((url, str(dest)))

    if not tasks:
        console.print("[yellow]No image URLs found. Check --img-col matches your CSV column name.")
        return out_dir / "download_report.csv"

    console.print(f"[cyan]Downloading {len(tasks)} images -> {out_dir}")

    # Track downloaded MD5s to skip duplicates
    seen_md5: set[str] = set()
    results = []

    with Progress(

        TextColumn("[cyan]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task("Downloading...", total=len(tasks))

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_download_one, url, Path(dest)): (url, dest) for url, dest in tasks}

            for future in as_completed(futures):
                url, status, msg = future.result()
                dest_path = Path(futures[future][1])

                if status == 'ok' and skip_duplicates and dest_path.exists():
                    md5 = _md5_of_file(dest_path)
                    if md5 in seen_md5:
                        dest_path.unlink()
                        status, msg = 'skip_dup', 'Duplicate MD5'
                    else:
                        seen_md5.add(md5)

                results.append({'url': url, 'dest': msg, 'status': status})
                progress.advance(task_id)

    # Write download report
    report_path = out_dir / "download_report.csv"
    pd.DataFrame(results).to_csv(report_path, index=False, encoding='utf-8-sig')

    ok = sum(1 for r in results if r['status'] == 'ok')
    dup = sum(1 for r in results if r['status'] == 'skip_dup')
    err = sum(1 for r in results if r['status'] == 'error')
    console.print(f"\n[bold green]OK Done - {ok} downloaded, {dup} skipped (duplicate), {err} failed")
    console.print(f"[cyan]Report -> {report_path}")
    return report_path


# ── CLI entry point ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    import argparse

    parser = argparse.ArgumentParser(description="ScrapeForge Image Downloader")
    parser.add_argument("csv", help="Path to results.csv")
    parser.add_argument("--img-col", default="image_urls", help="Image URL column(s), comma-separated")
    parser.add_argument("--out-dir", default="downloads", help="Output directory")
    parser.add_argument("--name-col", default="_url", help="Column for item name/slug")
    parser.add_argument("--workers", type=int, default=8, help="Parallel download threads")
    parser.add_argument("--no-dedup", action="store_true", help="Don't skip duplicate images")
    args = parser.parse_args()

    download_images_from_csv(
        args.csv,
        img_col=args.img_col,
        out_dir=args.out_dir,
        name_col=args.name_col,
        workers=args.workers,
        skip_duplicates=not args.no_dedup,
    )
