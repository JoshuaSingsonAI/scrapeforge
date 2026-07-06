"""
ui.py — ScrapeForge Local Dashboard (Streamlit)

Provides a browser-based UI to:
  - Launch harvest + extract scrape jobs
  - Monitor all jobs with live status
  - Browse and download results CSVs
  - View live log tail and structured events

Run with:
    streamlit run ui.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import threading
from pathlib import Path
from typing import Optional

import pandas as pd
import streamlit as st
from streamlit.runtime.scriptrunner import add_script_run_ctx

# ── Page Config (must be first Streamlit call) ─────────────────────────────
st.set_page_config(
    page_title="ScrapeForge",
    page_icon="🕷️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Import local modules ────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))
from db import init_db, list_jobs, get_job, count_links, DB_PATH
from config import load_config, config_summary
from logger import MAIN_LOG, ERROR_LOG, EVENTS_JSONL, LOG_DIR

init_db()

# ── Styling ─────────────────────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=Fira+Code:wght@400;500&display=swap');

html, body, [class*="css"] {
    font-family: 'Inter', sans-serif;
}

/* Dark theme override */
.stApp {
    background: #080e1c;
    color: #e2e8f0;
}

/* Header */
.sf-header {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 18px 0 8px;
    border-bottom: 1px solid #1e293b;
    margin-bottom: 24px;
}
.sf-header h1 {
    margin: 0;
    font-size: 22px;
    font-weight: 700;
    background: linear-gradient(135deg, #00d4ff, #0ea5e9);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
}
.sf-header .sf-subtitle {
    color: #475569;
    font-size: 12px;
    margin-top: 2px;
}

/* Metric cards */
.sf-metric-row {
    display: flex;
    gap: 12px;
    margin-bottom: 20px;
}
.sf-metric {
    background: #111827;
    border: 1px solid #1e293b;
    border-radius: 10px;
    padding: 16px 20px;
    flex: 1;
    text-align: center;
}
.sf-metric .val {
    font-size: 28px;
    font-weight: 700;
    color: #00d4ff;
}
.sf-metric .lbl {
    font-size: 11px;
    color: #475569;
    margin-top: 2px;
    text-transform: uppercase;
    letter-spacing: 0.8px;
}

/* Status badge */
.badge-done     { background:#052e16; color:#22c55e; border:1px solid #166534; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:600; }
.badge-running  { background:#0c1a3a; color:#60a5fa; border:1px solid #1d4ed8; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:600; }
.badge-paused   { background:#1c1300; color:#fbbf24; border:1px solid #92400e; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:600; }
.badge-failed   { background:#2a0a0a; color:#f87171; border:1px solid #7f1d1d; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:600; }
.badge-pending  { background:#1a1a2e; color:#94a3b8; border:1px solid #334155; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:600; }

/* Log area */
.sf-log {
    background: #070d1a;
    border: 1px solid #1e293b;
    border-radius: 8px;
    padding: 14px 16px;
    font-family: 'Fira Code', monospace;
    font-size: 11px;
    line-height: 1.7;
    max-height: 480px;
    overflow-y: auto;
    color: #94a3b8;
    white-space: pre-wrap;
    word-break: break-all;
}

/* Hide Streamlit chrome (Deploy button, toolbar, footer, hamburger) */
#MainMenu { visibility: hidden; }
header[data-testid="stHeader"] { background: transparent; }
div[data-testid="stToolbar"] { display: none !important; }
.stDeployButton { display: none !important; }
footer { display: none !important; }
div[data-testid="stDecoration"] { display: none !important; }

/* Section titles */
.sf-section {
    font-size: 10px;
    font-weight: 700;
    color: #475569;
    letter-spacing: 1.2px;
    text-transform: uppercase;
    margin-bottom: 10px;
    margin-top: 4px;
}

/* Progress bar custom */
.stProgress > div > div {
    background: linear-gradient(90deg, #0ea5e9, #22c55e) !important;
    border-radius: 4px;
}

/* Input styling */
.stTextInput input, .stSelectbox select, .stNumberInput input {
    background: #111827 !important;
    border: 1px solid #1e293b !important;
    color: #e2e8f0 !important;
}

/* Tabs */
.stTabs [data-baseweb="tab-list"] {
    gap: 4px;
    background: #0b1120;
    border-radius: 8px;
    padding: 4px;
    border: 1px solid #1e293b;
}
.stTabs [data-baseweb="tab"] {
    color: #475569;
    border-radius: 6px;
    font-size: 13px;
    font-weight: 500;
}
.stTabs [aria-selected="true"] {
    color: #00d4ff !important;
    background: #0f1e32 !important;
}

/* Buttons */
.stButton button {
    background: linear-gradient(135deg, #0ea5e9, #0284c7);
    color: white;
    border: none;
    border-radius: 6px;
    font-weight: 600;
    font-size: 13px;
    padding: 8px 18px;
    transition: filter 0.15s;
}
.stButton button:hover {
    filter: brightness(1.12);
}

div[data-testid="stForm"] {
    background: #0b1120;
    border: 1px solid #1e293b;
    border-radius: 10px;
    padding: 20px;
}
</style>
""", unsafe_allow_html=True)


# ── Helpers ──────────────────────────────────────────────────────────────────

def status_badge(status: str) -> str:
    cls = f"badge-{status.lower()}"
    icons = {"DONE": "✓", "RUNNING": "⟳", "PAUSED": "⏸", "FAILED": "✗", "PENDING": "…"}
    return f'<span class="{cls}">{icons.get(status, "")} {status}</span>'


def get_all_configs() -> list[Path]:
    configs_dir = Path("configs")
    if not configs_dir.exists():
        return []
    return sorted(configs_dir.glob("*.json"))


def _tail_file(path: Path, n: int = 80) -> list[str]:
    if not path.exists():
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return lines[-n:]
    except Exception:
        return []


def _colorise_log_line(line: str) -> str:
    line = line.rstrip()
    if "| ERROR" in line or "| CRITICAL" in line or "FAILED" in line:
        return f'<span style="color:#f87171">{line}</span>'
    elif "| WARNING" in line or "RETRY" in line:
        return f'<span style="color:#fbbf24">{line}</span>'
    elif "| INFO" in line or "DONE" in line:
        return f'<span style="color:#86efac">{line}</span>'
    elif "| DEBUG" in line:
        return f'<span style="color:#475569">{line}</span>'
    return f'<span style="color:#64748b">{line}</span>'


def _colorise_event_line(line: str) -> str:
    line = line.strip()
    try:
        ev = json.loads(line)
        event = ev.get("event", "?")
        ts = ev.get("ts", "")[:19]
        rest = {k: v for k, v in ev.items() if k not in ("event", "ts")}
        colors = {
            "ITEM_DONE": "#22c55e", "ITEM_FAILED": "#f87171", "ITEM_RETRY": "#fbbf24",
            "HARVEST_DONE": "#60a5fa", "HARVEST_FAILED": "#f87171", "EXTRACT_DONE": "#60a5fa",
            "EXTRACT_START": "#a78bfa", "HARVEST_START": "#a78bfa",
            "FETCH_FAILED": "#f87171", "FETCH_RETRY": "#fbbf24", "SCROLL_END": "#60a5fa",
        }
        color = colors.get(event, "#94a3b8")
        rest_str = "  ".join(f"{k}={v}" for k, v in list(rest.items())[:5])
        return (
            f'<span style="color:#475569">{ts}</span>  '
            f'<span style="color:{color};font-weight:600">{event:<22}</span>  '
            f'<span style="color:#64748b">{rest_str}</span>'
        )
    except Exception:
        return f'<span style="color:#475569">{line}</span>'


def launch_job_process(
    config_path: str,
    start_url: str,
    fmt: str,
    delay_min: float = 1.0,
    delay_max: float = 3.0,
    concurrency: int = 5,
) -> subprocess.Popen:
    """Launch `python cli.py run` as a background subprocess."""
    cmd = [
        sys.executable, "cli.py", "run",
        config_path, "--url", start_url,
        "--format", fmt,
        "--delay-min", str(delay_min),
        "--delay-max", str(delay_max),
        "--concurrency", str(concurrency),
    ]
    return subprocess.Popen(
        cmd,
        cwd=str(Path(__file__).parent),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )


# ── Header ───────────────────────────────────────────────────────────────────
st.markdown("""
<div class="sf-header">
  <span style="font-size:32px">🕷️</span>
  <div>
    <h1>ScrapeForge</h1>
    <div class="sf-subtitle">Personal E-Commerce Scraper Dashboard</div>
  </div>
</div>
""", unsafe_allow_html=True)


# ── Global stats bar ─────────────────────────────────────────────────────────
all_jobs = [dict(r) for r in list_jobs()]
total_jobs = len(all_jobs)
running = sum(1 for j in all_jobs if j["status"] == "RUNNING")
done = sum(1 for j in all_jobs if j["status"] == "DONE")
total_items = sum(j.get("done_count", 0) for j in all_jobs)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Total Jobs", total_jobs)
c2.metric("Running", running)
c3.metric("Completed", done)
c4.metric("Items Scraped", f"{total_items:,}")

st.markdown("---")


# ── Tabs ─────────────────────────────────────────────────────────────────────
tab_new, tab_jobs, tab_results, tab_logs, tab_configs, tab_downloads = st.tabs([
    "🚀  New Job",
    "📊  Jobs",
    "📁  Results",
    "🪵  Logs",
    "⚙️  Configs",
    "🖼️  Downloads",
])


# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — New Job
# ══════════════════════════════════════════════════════════════════════════════
with tab_new:
    st.markdown('<div class="sf-section">Launch a new scrape job</div>', unsafe_allow_html=True)

    configs = get_all_configs()
    config_names = [c.name for c in configs]

    if not configs:
        st.warning("No config files found in `configs/`. Use the Chrome Extension to generate one first.")
    else:
        with st.form("new_job_form"):
            col_left, col_right = st.columns([2, 1])

            with col_left:
                selected_config_name = st.selectbox(
                    "Selector Config",
                    options=config_names,
                    help="JSON config file exported from the Chrome Extension",
                )
                start_url = st.text_input(
                    "Start URL",
                    placeholder="https://example.com/shop",
                    help="The listing page URL to start crawling from",
                )

            with col_right:
                fmt = st.selectbox(
                    "Export Format",
                    options=["csv", "json", "both"],
                    index=0,
                )
                st.markdown("<br>", unsafe_allow_html=True)

            # ── Rate limiting controls ── loaded from config, overrideable per-run
            cfg_preview = None
            if selected_config_name:
                cfg_path_prev = Path("configs") / selected_config_name
                try:
                    cfg_preview = load_config(cfg_path_prev)
                except Exception:
                    cfg_preview = None

            default_delay_min  = float(cfg_preview.delay_min  if cfg_preview else 1.0)
            default_delay_max  = float(cfg_preview.delay_max  if cfg_preview else 3.0)
            default_concurrency = int(cfg_preview.concurrency if cfg_preview else 5)

            st.markdown("##### ⚡ Rate Limiting *(overrides config for this run)*")
            rl_col1, rl_col2, rl_col3 = st.columns(3)
            with rl_col1:
                ui_delay_min = st.slider(
                    "Delay Min (s)",
                    min_value=0.0, max_value=10.0,
                    value=default_delay_min, step=0.5,
                    help="Minimum polite delay between requests",
                )
            with rl_col2:
                ui_delay_max = st.slider(
                    "Delay Max (s)",
                    min_value=0.0, max_value=30.0,
                    value=max(default_delay_max, ui_delay_min), step=0.5,
                    help="Maximum polite delay between requests",
                )
            with rl_col3:
                ui_concurrency = st.slider(
                    "Workers",
                    min_value=1, max_value=20,
                    value=default_concurrency, step=1,
                    help="Parallel extraction workers (keep <= 8 to be polite)",
                )

            # Config preview expander
            if cfg_preview:
                with st.expander("📋 Config Preview", expanded=False):
                    summary = config_summary(cfg_preview)
                    for k, v in summary.items():
                        st.markdown(f"**{k}:** `{v}`")
            elif selected_config_name:
                try:
                    cfg_err = load_config(Path("configs") / selected_config_name)
                except Exception as e:
                    st.error(f"Invalid config: {e}")

            submitted = st.form_submit_button("⚡ Launch Scrape Job", use_container_width=True)

        if submitted:
            if not start_url.strip():
                st.error("Please enter a Start URL.")
            else:
                cfg_path = str(Path("configs") / selected_config_name)
                st.info(f"Launching job: `{selected_config_name}` → `{start_url}`")

                # Launch via CLI subprocess (non-blocking)
                proc = launch_job_process(
                    cfg_path, start_url.strip(), fmt,
                    delay_min=ui_delay_min,
                    delay_max=max(ui_delay_max, ui_delay_min),
                    concurrency=ui_concurrency,
                )
                st.session_state["active_proc"] = proc
                st.success(
                    "✅ Job launched in background! Switch to the **📊 Jobs** tab to monitor progress. "
                    "Refresh the page after a moment to see the new job."
                )

        # Tips
        with st.expander("💡 How to use", expanded=len(all_jobs) == 0):
            st.markdown("""
1. **Install the Chrome Extension** (load `extension/` folder in Chrome → Developer Mode)
2. **Visit the shop listing page** you want to scrape
3. **Open the extension**, click **Inspect ON**, hover over item links → click **Set as Listing Selector**
4. **Navigate to an item detail page**, tag the fields you want (Title, Price, Images…)
5. Click **⬇ Export Config JSON** — save it into the `configs/` folder
6. Come back here, pick that config, paste the shop URL, and hit **Launch**

**Pro tip:** The `configs/shopify_generic.json` config works out-of-the-box on most Shopify stores.
""")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — Jobs
# ══════════════════════════════════════════════════════════════════════════════
with tab_jobs:
    st.markdown('<div class="sf-section">All scrape jobs</div>', unsafe_allow_html=True)

    col_refresh, col_spacer = st.columns([1, 5])
    with col_refresh:
        if st.button("🔄 Refresh", key="refresh_jobs"):
            st.rerun()

    if not all_jobs:
        st.info("No jobs yet. Go to **🚀 New Job** to start your first scrape.")
    else:
        # Build display table
        rows = []
        for j in all_jobs:
            counts = count_links(j["id"])
            total_links = counts.get("total", 0) or 0
            done_links  = counts.get("done", 0) or 0
            failed_links = counts.get("failed", 0) or 0
            pct = (done_links / total_links * 100) if total_links > 0 else 0

            from urllib.parse import urlparse
            domain = urlparse(j["target_url"]).netloc or j["target_url"][:40]

            rows.append({
                "id_short":  j["id"][:8] + "…",
                "status":    j["status"],
                "domain":    domain,
                "done":      done_links,
                "total":     total_links,
                "failed":    failed_links,
                "pct":       pct,
                "created":   j["created_at"][:16].replace("T", " "),
                "job_id":    j["id"],
                "output_dir": j.get("output_dir", ""),
            })

        # Render each job as a card
        for row in rows:
            with st.container():
                c1, c2, c3, c4, c5 = st.columns([2, 1.2, 1.2, 1.2, 1.8])
                with c1:
                    st.markdown(
                        f'<span style="color:#94a3b8;font-size:12px;font-family:monospace">{row["id_short"]}</span> '
                        f'<span style="color:#e2e8f0;font-weight:600">{row["domain"]}</span>',
                        unsafe_allow_html=True
                    )
                    st.markdown(f'<span style="color:#475569;font-size:11px">{row["created"]}</span>', unsafe_allow_html=True)
                with c2:
                    st.markdown(status_badge(row["status"]), unsafe_allow_html=True)
                with c3:
                    if row["total"] > 0:
                        st.progress(row["pct"] / 100, text=f"{row['done']}/{row['total']} ({row['pct']:.0f}%)")
                    else:
                        st.markdown('<span style="color:#475569;font-size:11px">No links yet</span>', unsafe_allow_html=True)
                with c4:
                    if row["failed"] > 0:
                        st.markdown(f'<span style="color:#f87171;font-size:12px">✗ {row["failed"]} failed</span>', unsafe_allow_html=True)
                    else:
                        st.markdown(f'<span style="color:#22c55e;font-size:12px">✓ Clean</span>', unsafe_allow_html=True)
                with c5:
                    btn_col1, btn_col2 = st.columns(2)
                    out = Path(row["output_dir"]) if row["output_dir"] else None
                    csv_path = out / "results.csv" if out else None

                    with btn_col1:
                        if csv_path and csv_path.exists():
                            with open(csv_path, "rb") as f:
                                st.download_button(
                                    "⬇ CSV",
                                    data=f,
                                    file_name=f"results_{row['id_short']}.csv",
                                    mime="text/csv",
                                    key=f"dl_{row['job_id']}",
                                )
                        excel_path = out / "results.xlsx" if out else None
                        if excel_path and excel_path.exists():
                            with open(excel_path, "rb") as f:
                                st.download_button(
                                    "⬇ Excel",
                                    data=f,
                                    file_name=f"results_{row['id_short']}.xlsx",
                                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                    key=f"dl_xl_{row['job_id']}",
                                )
                    with btn_col2:
                        if row["status"] in ("PAUSED", "FAILED"):
                            if st.button("▶ Resume", key=f"resume_{row['job_id']}"):
                                proc = subprocess.Popen(
                                    [sys.executable, "cli.py", "resume", row["job_id"]],
                                    cwd=str(Path(__file__).parent),
                                )
                                st.success(f"Resuming job {row['id_short']}…")
                                time.sleep(1)
                                st.rerun()

                st.markdown('<hr style="border-top:1px solid #1e293b;margin:8px 0">', unsafe_allow_html=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — Results
# ══════════════════════════════════════════════════════════════════════════════
with tab_results:
    st.markdown('<div class="sf-section">Browse scraped results</div>', unsafe_allow_html=True)

    # Build list of available result CSVs
    jobs_dir = Path("data") / "jobs"
    result_files = []
    if jobs_dir.exists():
        for job_dir in sorted(jobs_dir.iterdir(), reverse=True):
            csv = job_dir / "results.csv"
            if csv.exists():
                job_id = job_dir.name
                job_row = get_job(job_id)
                if job_row:
                    from urllib.parse import urlparse
                    domain = urlparse(dict(job_row)["target_url"]).netloc or job_id[:12]
                else:
                    domain = job_id[:16]
                result_files.append({
                    "label": f"{domain}  ({job_id[:8]}…)  — {csv.stat().st_size // 1024} KB",
                    "csv":   csv,
                    "job_id": job_id,
                })

    if not result_files:
        st.info("No result files yet. Complete a scrape job first.")
    else:
        chosen = st.selectbox(
            "Select result file",
            options=range(len(result_files)),
            format_func=lambda i: result_files[i]["label"],
        )
        chosen_file = result_files[chosen]
        csv_path = chosen_file["csv"]

        # Load with pagination
        try:
            df = pd.read_csv(csv_path, encoding="utf-8-sig", dtype=str).fillna("")
            total_rows = len(df)
            total_cols = len(df.columns)

            # Stats strip
            m1, m2, m3 = st.columns(3)
            m1.metric("Rows", f"{total_rows:,}")
            m2.metric("Columns", total_cols)
            fill_pct = f"{(df != '').values.mean() * 100:.1f}%"
            m3.metric("Overall Fill Rate", fill_pct)

            # Column fill breakdown
            with st.expander("📊 Column fill rates"):
                fill_data = []
                for col in df.columns:
                    filled = int((df[col] != "").sum())
                    fill_data.append({
                        "Column": col,
                        "Filled": filled,
                        "Missing": total_rows - filled,
                        "Fill %": f"{filled / total_rows * 100:.1f}%" if total_rows else "0%",
                    })
                st.dataframe(pd.DataFrame(fill_data), use_container_width=True, hide_index=True)

            # View Mode Toggle
            view_mode = st.radio("Display Mode", ["Table", "Image Gallery"], horizontal=True)

            if view_mode == "Table":
                # Paginated data table
                PAGE_SIZE = 50
                page = st.number_input("Page", min_value=1, max_value=max(1, (total_rows - 1) // PAGE_SIZE + 1), value=1)
                start = (page - 1) * PAGE_SIZE
                st.dataframe(df.iloc[start:start + PAGE_SIZE], use_container_width=True, height=420)
            else:
                # Gallery mode
                img_cols = [c for c in df.columns if any(kw in c.lower() for kw in ['image', 'img', 'src', 'photo', 'picture'])]
                img_col = img_cols[0] if img_cols else None
                title_cols = [c for c in df.columns if 'title' in c.lower() or 'name' in c.lower()]
                title_col = title_cols[0] if title_cols else df.columns[0]
                
                if not img_col:
                    st.warning("No image column detected (looking for fields with 'image', 'img', 'src', etc). Gallery view requires an image field.")
                else:
                    PAGE_SIZE = 24
                    page = st.number_input("Gallery Page", min_value=1, max_value=max(1, (total_rows - 1) // PAGE_SIZE + 1), value=1)
                    start = (page - 1) * PAGE_SIZE
                    
                    st.markdown("<br>", unsafe_allow_html=True)
                    cols = st.columns(4)
                    for i, (_, row) in enumerate(df.iloc[start:start + PAGE_SIZE].iterrows()):
                        with cols[i % 4]:
                            # Show first image
                            url_string = row.get(img_col, "")
                            first_img = url_string.split(';')[0].strip() if url_string else ""
                            if first_img.startswith('http'):
                                st.image(first_img, use_container_width=True)
                            else:
                                st.markdown("<div style='height:150px; background:#1e293b; border-radius:8px; display:flex; align-items:center; justify-content:center; color:#64748b'>No Image</div>", unsafe_allow_html=True)
                            
                            st.markdown(f"<div style='font-weight:600; margin-top:8px; line-height:1.3'>{row.get(title_col, 'Untitled')}</div>", unsafe_allow_html=True)
                            
                            # Try to find a price field
                            price_cols = [c for c in df.columns if 'price' in c.lower() or 'cost' in c.lower()]
                            if price_cols and row.get(price_cols[0]):
                                st.markdown(f"<div style='color:#10b981; font-weight:600; margin-top:4px'>{row[price_cols[0]]}</div>", unsafe_allow_html=True)
                            else:
                                st.markdown("<div style='height:1px; margin-top:28px'></div>", unsafe_allow_html=True)
                            
                            if row.get('_url'):
                                st.markdown(f"[View Listing]({row.get('_url')})")
                            st.markdown("---")

            # Download
            st.markdown("---")
            dl_col1, dl_col2 = st.columns(2)
            with dl_col1:
                with open(csv_path, "rb") as f:
                    st.download_button(
                        "⬇ Download Full CSV",
                        data=f,
                        file_name=csv_path.name,
                        mime="text/csv",
                        use_container_width=True,
                    )
            with dl_col2:
                excel_path = csv_path.parent / "results.xlsx"
                if excel_path.exists():
                    with open(excel_path, "rb") as f:
                        st.download_button(
                            "⬇ Download Excel (.xlsx)",
                            data=f,
                            file_name=excel_path.name,
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            use_container_width=True,
                        )
                else:
                    st.download_button("⬇ Download Excel", data=b"", disabled=True, use_container_width=True, help="To generate Excel, run 'cli.py export [job_id] --format excel' or run new jobs with '--format all'")

            # Failed items report
            failed_csv = csv_path.parent / "failed_items.csv"
            if failed_csv.exists():
                st.markdown("---")
                st.markdown("**⚠ Failed items report:**")
                fail_df = pd.read_csv(failed_csv, dtype=str).fillna("")
                st.dataframe(fail_df, use_container_width=True, height=200)

            # ── AI Enrichment panel ──────────────────────────────────────────
            st.markdown("---")
            with st.expander("🤖 AI Enrichment (Ollama — free & local)", expanded=False):
                from ai_enricher import ollama_is_running, ollama_list_models, ollama_best_model

                ollama_ok   = ollama_is_running()
                model_list  = ollama_list_models() if ollama_ok else []
                best_model  = ollama_best_model()  if ollama_ok else ""

                # Status badge
                if ollama_ok:
                    st.markdown(
                        f'<span style="background:#052e16;color:#22c55e;border:1px solid #166534;'
                        f'padding:3px 10px;border-radius:4px;font-size:12px;font-weight:600">'
                        f'⚡ Ollama running — {len(model_list)} model{"s" if len(model_list)!=1 else ""} available</span>',
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        '<span style="background:#2a0a0a;color:#f87171;border:1px solid #7f1d1d;'
                        'padding:3px 10px;border-radius:4px;font-size:12px;font-weight:600">'
                        '✗ Ollama not running — start with: <code>ollama serve</code></span>',
                        unsafe_allow_html=True,
                    )

                st.markdown("<br>", unsafe_allow_html=True)
                st.markdown(
                    "Ollama reads each row and fills **empty fields** using your chosen model. "
                    "Existing values are **never overwritten**. Results save to `results_enriched.csv`."
                )

                ec1, ec2 = st.columns([2, 1])
                with ec1:
                    enrich_fields = st.text_input(
                        "Fields to fill (comma-separated)",
                        value="category, material, condition, period",
                        key="enrich_fields",
                        help="Only rows missing these fields will be processed",
                        disabled=not ollama_ok,
                    )
                    enrich_context = st.text_input(
                        "Domain context (optional)",
                        placeholder="e.g. antique furniture listings from 1stdibs.com",
                        key="enrich_context",
                        help="Hint sent to the model in every prompt — improves accuracy",
                        disabled=not ollama_ok,
                    )
                with ec2:
                    model_options = model_list if model_list else [(best_model or "llama3.2") if ollama_ok else "—"]
                    enrich_model = st.selectbox(
                        "Model",
                        options=model_options,
                        index=0,
                        key="enrich_model",
                        disabled=not ollama_ok,
                    )
                    enrich_concurrency = st.slider(
                        "Concurrency",
                        min_value=1, max_value=6, value=3,
                        key="enrich_concurrency",
                        help="Parallel Ollama workers. Keep <= 4 to avoid GPU memory issues.",
                        disabled=not ollama_ok,
                    )

                enriched_csv = csv_path.parent / "results_enriched.csv"

                btn_col, dl_col = st.columns([2, 1])
                with btn_col:
                    if st.button("⚡ Run AI Enrichment", key="enrich_run_btn",
                                 disabled=not ollama_ok, type="primary",
                                 use_container_width=True):
                        fields_clean = ",".join(f.strip() for f in enrich_fields.split(",") if f.strip())
                        cmd = [
                            sys.executable, "cli.py", "enrich",
                            chosen_file["job_id"],
                            "--fields",      fields_clean,
                            "--model",       enrich_model,
                            "--concurrency", str(enrich_concurrency),
                        ]
                        if enrich_context.strip():
                            cmd += ["--context", enrich_context.strip()]
                        proc = subprocess.Popen(
                            cmd,
                            cwd=str(Path(__file__).parent),
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                        )
                        st.session_state["enrich_proc"] = proc
                        st.info(
                            f"⚡ Enrichment started in background using **{enrich_model}** "
                            f"on fields: `{fields_clean}`. "
                            "Check the **🪵 Logs** tab for real-time progress, "
                            "then refresh this tab to download the enriched CSV."
                        )

                with dl_col:
                    if enriched_csv.exists():
                        with open(enriched_csv, "rb") as ef:
                            st.download_button(
                                "⬇ Download Enriched CSV",
                                data=ef,
                                file_name="results_enriched.csv",
                                mime="text/csv",
                                key="dl_enriched",
                                use_container_width=True,
                            )
                    else:
                        st.markdown(
                            '<span style="color:#475569;font-size:12px">Enriched CSV will appear here after run completes</span>',
                            unsafe_allow_html=True,
                        )

            # ── Image Downloader panel — link to dedicated tab ───────────────────────
            st.markdown("---")
            st.info(
                "🖼️ **Download Images** — Switch to the **🖼️ Downloads** tab to bulk-download "
                "images from this result file with full controls (workers, deduplication, folder browser)."
            )

        except Exception as e:
            st.error(f"Could not load results: {e}")




# ══════════════════════════════════════════════════════════════════════════════
# TAB 4 — Logs
# ══════════════════════════════════════════════════════════════════════════════
with tab_logs:
    st.markdown('<div class="sf-section">Live log viewer</div>', unsafe_allow_html=True)

    log_col, ctrl_col = st.columns([4, 1])

    with ctrl_col:
        log_mode = st.radio(
            "Log source",
            options=["Main Log", "Errors Only", "Events (JSON)"],
            index=0,
        )
        n_lines = st.slider("Lines to show", 20, 200, 80, 10)
        auto_refresh = st.checkbox("Auto-refresh (5s)", value=False)
        if st.button("🔄 Refresh Now", key="refresh_logs"):
            st.rerun()

    with log_col:
        if log_mode == "Main Log":
            path = MAIN_LOG
            label = "scrapeforge.log"
            lines = _tail_file(path, n_lines)
            colorised = "\n".join(_colorise_log_line(l) for l in lines) if lines else '<span style="color:#475569">No log data yet.</span>'
        elif log_mode == "Errors Only":
            path = ERROR_LOG
            label = "scrapeforge_errors.log"
            lines = _tail_file(path, n_lines)
            colorised = "\n".join(_colorise_log_line(l) for l in lines) if lines else '<span style="color:#22c55e">No errors recorded — clean run! ✓</span>'
        else:
            path = EVENTS_JSONL
            label = "events.jsonl"
            lines = _tail_file(path, n_lines)
            colorised = "\n".join(_colorise_event_line(l) for l in lines) if lines else '<span style="color:#475569">No events yet.</span>'

        st.markdown(f'<div style="color:#475569;font-size:11px;margin-bottom:6px">📄 {label}</div>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="sf-log">{colorised}</div>',
            unsafe_allow_html=True,
        )

    # Auto-refresh
    if auto_refresh:
        time.sleep(5)
        st.rerun()

# ══════════════════════════════════════════════════════════════════════════════
# TAB 5 — Config Manager
# ══════════════════════════════════════════════════════════════════════════════
with tab_configs:
    st.markdown('<div class="sf-section">Create, edit and save scrape configs</div>', unsafe_allow_html=True)

    # ── Session state initialisation ─────────────────────────────────────────
    if "cfg_detail_fields" not in st.session_state:
        st.session_state.cfg_detail_fields = [
            {"field": "title",       "selector": "", "attribute": "text", "multiple": False, "separator": ";"},
            {"field": "price",       "selector": "", "attribute": "text", "multiple": False, "separator": ";"},
            {"field": "image_urls",  "selector": "", "attribute": "src",  "multiple": True,  "separator": ";"},
        ]
    if "cfg_edit_mode" not in st.session_state:
        st.session_state.cfg_edit_mode = "form"   # "form" | "json"
    if "cfg_raw_json" not in st.session_state:
        st.session_state.cfg_raw_json = ""
    if "cfg_delete_confirm" not in st.session_state:
        st.session_state.cfg_delete_confirm = None

    # ── Load existing config for editing ─────────────────────────────────────
    existing_configs = get_all_configs()
    existing_names = ["— New config —"] + [c.name for c in existing_configs]

    load_col, mode_col = st.columns([3, 1])
    with load_col:
        load_choice = st.selectbox("Load existing config to edit", options=existing_names, key="cfg_load_choice")
    with mode_col:
        st.markdown("<br>", unsafe_allow_html=True)
        edit_mode = st.radio("Editor mode", ["Form", "Raw JSON"], horizontal=True, key="cfg_editor_mode",
                             label_visibility="collapsed")

    if load_choice != "— New config —":
        load_btn_col, del_btn_col, _ = st.columns([1, 1, 4])
        with load_btn_col:
            if st.button("📂 Load into editor", key="cfg_load_btn"):
                try:
                    loaded = json.loads((Path("configs") / load_choice).read_text(encoding="utf-8"))
                    # Populate form fields from loaded config
                    st.session_state["cfg_domain"]           = loaded.get("site_domain", "")
                    st.session_state["cfg_version"]          = loaded.get("version", "1.0")
                    st.session_state["cfg_fetcher"]          = loaded.get("fetcher", "stealthy")
                    st.session_state["cfg_listing_fetcher"]  = loaded.get("listing_fetcher", "stealthy")
                    st.session_state["cfg_concurrency"]      = loaded.get("concurrency", 5)
                    st.session_state["cfg_delay_min"]        = float(loaded.get("delay_min", 1.0))
                    st.session_state["cfg_delay_max"]        = float(loaded.get("delay_max", 3.0))
                    st.session_state["cfg_max_retries"]      = loaded.get("max_retries", 3)
                    lst = loaded.get("listing", {})
                    st.session_state["cfg_item_link_sel"]    = lst.get("item_link_selector", "")
                    st.session_state["cfg_item_link_attr"]   = lst.get("item_link_attribute", "href")
                    st.session_state["cfg_item_link_prefix"] = lst.get("item_link_prefix", "")
                    st.session_state["cfg_next_page_sel"]    = lst.get("next_page_selector") or ""
                    st.session_state["cfg_scroll_trigger"]   = lst.get("scroll_trigger", False)
                    st.session_state["cfg_scroll_target"]    = lst.get("scroll_target_selector") or ""
                    st.session_state["cfg_max_pages"]        = lst.get("max_pages", 500)
                    # Detail fields
                    detail = []
                    for d in loaded.get("detail", []):
                        if "_comment" in d:
                            continue
                        detail.append({
                            "field":     d.get("field", ""),
                            "selector":  d.get("selector") or "; ".join(d.get("selectors", [])),
                            "attribute": d.get("attribute", "text"),
                            "multiple":  d.get("multiple", False),
                            "separator": d.get("separator", ";"),
                        })
                    st.session_state.cfg_detail_fields = detail or st.session_state.cfg_detail_fields
                    st.session_state.cfg_raw_json = json.dumps(loaded, indent=2)
                    st.session_state["cfg_filename"] = load_choice
                    st.success(f"Loaded `{load_choice}` into editor.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Failed to load: {e}")

        with del_btn_col:
            if st.session_state.cfg_delete_confirm != load_choice:
                if st.button("🗑 Delete", key="cfg_del_btn", type="secondary"):
                    st.session_state.cfg_delete_confirm = load_choice
                    st.rerun()
            else:
                st.warning(f"Delete `{load_choice}`?")
                confirm_col, cancel_col, _ = st.columns([1, 1, 2])
                with confirm_col:
                    if st.button("✓ Confirm", key="cfg_del_confirm", type="primary"):
                        (Path("configs") / load_choice).unlink(missing_ok=True)
                        st.session_state.cfg_delete_confirm = None
                        st.success(f"Deleted `{load_choice}`.")
                        st.rerun()
                with cancel_col:
                    if st.button("✕ Cancel", key="cfg_del_cancel"):
                        st.session_state.cfg_delete_confirm = None
                        st.rerun()

    st.markdown('<hr style="border-top:1px solid #1e293b;margin:12px 0">', unsafe_allow_html=True)

    # ══════════════════════════════════════════════════
    # FORM EDITOR
    # ══════════════════════════════════════════════════
    if edit_mode == "Form":
        left_col, right_col = st.columns([3, 2])

        with left_col:
            st.markdown('<div class="sf-section">General &amp; Fetcher Settings</div>', unsafe_allow_html=True)
            g1, g2 = st.columns(2)
            with g1:
                domain = st.text_input("Site domain", key="cfg_domain",
                                       placeholder="e.g.1stdibs.com",
                                       help="Human-readable domain label — no scraping logic depends on it")
                fetcher = st.selectbox("Detail fetcher", ["stealthy", "static", "dynamic"],
                                       key="cfg_fetcher",
                                       help="Used when scraping individual item detail pages")
                concurrency = st.number_input("Concurrency", 1, 50, key="cfg_concurrency",
                                              value=st.session_state.get("cfg_concurrency", 5),
                                              help="Parallel async fetch workers")
            with g2:
                version = st.text_input("Version", key="cfg_version",
                                        value=st.session_state.get("cfg_version", "1.0"))
                listing_fetcher = st.selectbox("Listing fetcher", ["stealthy", "static", "dynamic"],
                                               key="cfg_listing_fetcher",
                                               help="Used when crawling listing / pagination pages")
                d1, d2 = st.columns(2)
                with d1:
                    delay_min = st.number_input("Delay min (s)", 0.0, 30.0, step=0.5,
                                                value=float(st.session_state.get("cfg_delay_min", 1.0)),
                                                key="cfg_delay_min")
                with d2:
                    delay_max = st.number_input("Delay max (s)", 0.0, 30.0, step=0.5,
                                                value=float(st.session_state.get("cfg_delay_max", 3.0)),
                                                key="cfg_delay_max")

            st.markdown('<div class="sf-section" style="margin-top:14px">Listing Page Config</div>', unsafe_allow_html=True)
            item_link_sel    = st.text_input("Item link selector *", key="cfg_item_link_sel",
                                             placeholder="a.product-card, a[href*='/products/']",
                                             help="CSS selector that finds each item URL on the listing page")
            lc1, lc2 = st.columns(2)
            with lc1:
                item_link_attr   = st.text_input("Link attribute", key="cfg_item_link_attr",
                                                  value=st.session_state.get("cfg_item_link_attr", "href"),
                                                  help="Attribute to read from the link element (usually 'href')")
                next_page_sel    = st.text_input("Next page selector", key="cfg_next_page_sel",
                                                  placeholder="a[rel='next'], button.pagination-next",
                                                  help="Leave blank if infinite-scroll only")
                max_pages        = st.number_input("Max pages cap", 1, 5000,
                                                    value=int(st.session_state.get("cfg_max_pages", 500)),
                                                    key="cfg_max_pages")
            with lc2:
                item_link_prefix = st.text_input("URL prefix", key="cfg_item_link_prefix",
                                                  placeholder="https://www.mysite.com",
                                                  help="Prepend to relative URLs (leave blank if items have full URLs)")
                scroll_trigger   = st.checkbox("Infinite scroll", key="cfg_scroll_trigger",
                                                value=st.session_state.get("cfg_scroll_trigger", False),
                                                help="Enable if the listing page loads more items when you scroll")
                scroll_target    = st.text_input("Scroll target selector", key="cfg_scroll_target",
                                                  placeholder="div.item-card:last-of-type",
                                                  disabled=not st.session_state.get("cfg_scroll_trigger", False),
                                                  help="Last item in the list — scrolled into view to trigger more loads")

            # ── Detail Fields ────────────────────────────────────────────────
            st.markdown('<div class="sf-section" style="margin-top:14px">Detail Page Fields</div>', unsafe_allow_html=True)
            st.caption("Each field = one column in the output CSV.  Selector can be plain CSS or comma-separated list.")

            fields = st.session_state.cfg_detail_fields
            to_remove = None
            for i, fld in enumerate(fields):
                with st.container():
                    fc1, fc2, fc3, fc4, fc5 = st.columns([2, 4, 2, 1, 0.5])
                    with fc1:
                        fields[i]["field"] = st.text_input(
                            "Field name", value=fld["field"],
                            key=f"fld_name_{i}", placeholder="e.g. title",
                            label_visibility="collapsed"
                        )
                    with fc2:
                        fields[i]["selector"] = st.text_input(
                            "CSS selector", value=fld["selector"],
                            key=f"fld_sel_{i}", placeholder="h1.product-title",
                            label_visibility="collapsed"
                        )
                    with fc3:
                        fields[i]["attribute"] = st.selectbox(
                            "Attribute", options=["text", "href", "src", "data-src", "html", "alt"],
                            index=["text", "href", "src", "data-src", "html", "alt"].index(
                                fld["attribute"] if fld["attribute"] in ["text", "href", "src", "data-src", "html", "alt"] else "text"
                            ),
                            key=f"fld_attr_{i}",
                            label_visibility="collapsed"
                        )
                    with fc4:
                        fields[i]["multiple"] = st.checkbox(
                            "×N", value=fld["multiple"],
                            key=f"fld_multi_{i}",
                            help="Collect ALL matching elements (e.g. all images)"
                        )
                    with fc5:
                        if st.button("✕", key=f"fld_del_{i}", help="Remove this field"):
                            to_remove = i

            if to_remove is not None:
                st.session_state.cfg_detail_fields.pop(to_remove)
                st.rerun()

            if st.button("➕ Add field", key="cfg_add_field"):
                st.session_state.cfg_detail_fields.append(
                    {"field": "", "selector": "", "attribute": "text", "multiple": False, "separator": ";"}
                )
                st.rerun()

        # ── Live JSON Preview ─────────────────────────────────────────────────
        with right_col:
            st.markdown('<div class="sf-section">Live JSON Preview</div>', unsafe_allow_html=True)

            def _build_config_dict() -> dict:
                fields = st.session_state.cfg_detail_fields
                detail_out = []
                for f in fields:
                    if not f["field"] or not f["selector"]:
                        continue
                    d = {
                        "field":     f["field"].strip().replace(" ", "_"),
                        "selector":  f["selector"].strip(),
                        "attribute": f["attribute"],
                        "multiple":  f["multiple"],
                    }
                    if f["multiple"]:
                        d["separator"] = f.get("separator", ";")
                    detail_out.append(d)

                listing_out = {
                    "item_link_selector":  st.session_state.get("cfg_item_link_sel", ""),
                    "item_link_attribute": st.session_state.get("cfg_item_link_attr", "href"),
                    "next_page_selector":  st.session_state.get("cfg_next_page_sel") or None,
                    "scroll_trigger":      st.session_state.get("cfg_scroll_trigger", False),
                    "max_pages":           st.session_state.get("cfg_max_pages", 500),
                }
                prefix = st.session_state.get("cfg_item_link_prefix", "").strip()
                if prefix:
                    listing_out["item_link_prefix"] = prefix
                if st.session_state.get("cfg_scroll_trigger"):
                    scroll_tgt = st.session_state.get("cfg_scroll_target", "").strip()
                    if scroll_tgt:
                        listing_out["scroll_target_selector"] = scroll_tgt


                return {
                    "site_domain":     st.session_state.get("cfg_domain", "").strip(),
                    "version":         st.session_state.get("cfg_version", "1.0").strip(),
                    "fetcher":         st.session_state.get("cfg_fetcher", "stealthy"),
                    "listing_fetcher": st.session_state.get("cfg_listing_fetcher", "stealthy"),
                    "concurrency":     int(st.session_state.get("cfg_concurrency", 5)),
                    "delay_min":       float(st.session_state.get("cfg_delay_min", 1.0)),
                    "delay_max":       float(st.session_state.get("cfg_delay_max", 3.0)),
                    "max_retries":     int(st.session_state.get("cfg_max_retries", 3)),
                    "listing":         listing_out,
                    "detail":          detail_out,
                }

            try:
                preview_cfg = _build_config_dict()
                preview_json = json.dumps(preview_cfg, indent=2)
            except Exception as e:
                preview_json = f"// Error building preview: {e}"

            st.code(preview_json, language="json")

            # Filename + Save
            st.markdown('<div class="sf-section" style="margin-top:8px">Save Config</div>', unsafe_allow_html=True)
            default_fname = st.session_state.get("cfg_filename",
                (st.session_state.get("cfg_domain", "my_site").replace(".", "_") + ".json"))
            save_filename = st.text_input("Filename", value=default_fname,
                                          help="Saved to configs/ directory", key="cfg_save_filename")

            if st.button("💾 Save Config", key="cfg_save_btn", type="primary", use_container_width=True):
                fname = save_filename.strip()
                if not fname.endswith(".json"):
                    fname += ".json"
                try:
                    cfg_to_save = _build_config_dict()
                    # Validate
                    import jsonschema as _js
                    schema_path = Path("selector_schema.json")
                    if schema_path.exists():
                        schema = json.loads(schema_path.read_text(encoding="utf-8"))
                        _js.validate(instance=cfg_to_save, schema=schema)
                    # Write
                    out_path = Path("configs") / fname
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text(json.dumps(cfg_to_save, indent=2), encoding="utf-8")
                    st.success(f"✅ Saved → `configs/{fname}`")
                    st.session_state["cfg_filename"] = fname
                except Exception as e:
                    st.error(f"Validation error: {e}")

    # ══════════════════════════════════════════════════
    # RAW JSON EDITOR
    # ══════════════════════════════════════════════════
    else:
        st.caption("Paste or edit raw JSON below. The config will be validated against the schema before saving.")

        default_raw = st.session_state.get("cfg_raw_json") or json.dumps({
            "site_domain": "example.com",
            "version": "1.0",
            "fetcher": "stealthy",
            "listing_fetcher": "stealthy",
            "concurrency": 5,
            "delay_min": 1.0,
            "delay_max": 3.0,
            "max_retries": 3,
            "listing": {
                "item_link_selector": "a.product-link",
                "item_link_attribute": "href",
                "next_page_selector": None,
                "scroll_trigger": False,
                "max_pages": 500,
            },
            "detail": [
                {"field": "title",      "selector": "h1.product-title",  "attribute": "text"},
                {"field": "price",      "selector": "span.price",        "attribute": "text"},
                {"field": "image_urls", "selector": "img.product-image", "attribute": "src", "multiple": True},
            ]
        }, indent=2)

        raw_json = st.text_area(
            "Config JSON",
            value=default_raw,
            height=500,
            key="cfg_raw_textarea",
            label_visibility="collapsed",
        )

        # Validate panel
        valid_col, save_col = st.columns([1, 1])
        with valid_col:
            if st.button("✔ Validate JSON", key="cfg_raw_validate"):
                try:
                    parsed = json.loads(raw_json)
                    schema_path = Path("selector_schema.json")
                    if schema_path.exists():
                        import jsonschema as _js
                        schema = json.loads(schema_path.read_text(encoding="utf-8"))
                        _js.validate(instance=parsed, schema=schema)
                    st.success("✅ Valid JSON — matches schema.")
                    st.session_state.cfg_raw_json = raw_json
                except json.JSONDecodeError as e:
                    st.error(f"JSON syntax error: {e}")
                except Exception as e:
                    st.error(f"Schema violation: {e}")

        with save_col:
            raw_fname = st.text_input(
                "Filename",
                value=st.session_state.get("cfg_filename", "my_config.json"),
                key="cfg_raw_filename",
            )
            if st.button("💾 Save JSON", key="cfg_raw_save", type="primary"):
                fname = raw_fname.strip()
                if not fname.endswith(".json"):
                    fname += ".json"
                try:
                    parsed = json.loads(raw_json)
                    import jsonschema as _js
                    schema_path = Path("selector_schema.json")
                    if schema_path.exists():
                        schema = json.loads(schema_path.read_text(encoding="utf-8"))
                        _js.validate(instance=parsed, schema=schema)
                    out_path = Path("configs") / fname
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
                    st.success(f"✅ Saved → `configs/{fname}`")
                    st.session_state.cfg_raw_json = raw_json
                    st.session_state["cfg_filename"] = fname
                except json.JSONDecodeError as e:
                    st.error(f"JSON syntax error: {e}")
                except Exception as e:
                    st.error(f"Validation/save error: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 6 — Image Downloads
# ══════════════════════════════════════════════════════════════════════════════
with tab_downloads:
    import io
    import zipfile
    import os

    st.markdown('<div class="sf-section">Bulk image downloader</div>', unsafe_allow_html=True)
    st.caption(
        "Download all images referenced in a results CSV. "
        "Images are organised into per-item subfolders. "
        "MD5 deduplication skips identical files automatically."
    )

    # ── Step 1: Pick a result file ────────────────────────────────────────────
    st.markdown('<div class="sf-section" style="margin-top:4px">Step 1 — Pick a results CSV</div>', unsafe_allow_html=True)

    jobs_dir_dl = Path("data") / "jobs"
    dl_result_files = []
    if jobs_dir_dl.exists():
        for jd in sorted(jobs_dir_dl.iterdir(), reverse=True):
            csv = jd / "results.csv"
            if csv.exists():
                jid = jd.name
                jr  = get_job(jid)
                if jr:
                    from urllib.parse import urlparse as _up
                    dom = _up(dict(jr)["target_url"]).netloc or jid[:12]
                else:
                    dom = jid[:16]
                dl_result_files.append({
                    "label": f"{dom}  ({jid[:8]}…)  — {csv.stat().st_size // 1024} KB",
                    "csv":   csv,
                    "job_id": jid,
                })

    if not dl_result_files:
        st.info("No result files found. Complete a scrape job first, then come back here.")
    else:
        dl_chosen_idx = st.selectbox(
            "Select result CSV",
            options=range(len(dl_result_files)),
            format_func=lambda i: dl_result_files[i]["label"],
            key="dl_tab_csv_choice",
        )
        dl_chosen = dl_result_files[dl_chosen_idx]
        dl_csv_path = dl_chosen["csv"]

        # Auto-detect image columns
        try:
            _df_preview = pd.read_csv(dl_csv_path, encoding="utf-8-sig", dtype=str, nrows=1)
            _img_cols = [c for c in _df_preview.columns
                         if any(kw in c.lower() for kw in ("image", "img", "src", "photo", "picture"))]
            _all_cols = list(_df_preview.columns)
        except Exception:
            _img_cols = []
            _all_cols = []

        # ── Step 2: Configure download options ──────────────────────────────
        st.markdown('<div class="sf-section" style="margin-top:14px">Step 2 — Configure options</div>', unsafe_allow_html=True)

        opt_c1, opt_c2, opt_c3 = st.columns(3)
        with opt_c1:
            default_img_col = _img_cols[0] if _img_cols else "image_urls"
            dl_img_col_tab = st.text_input(
                "Image URL column",
                value=default_img_col,
                key="dl_tab_img_col",
                help="Column containing URLs (semicolon-separated for multiple images per row)",
            )
            dl_out_dir_tab = st.text_input(
                "Output folder",
                value=str(dl_csv_path.parent / "images"),
                key="dl_tab_out_dir",
                help="Images saved here, one subfolder per item",
            )

        with opt_c2:
            dl_workers = st.slider(
                "Download threads",
                min_value=1, max_value=32, value=8,
                key="dl_tab_workers",
                help="Higher = faster, but may trigger rate limits",
            )
            dl_name_col = st.text_input(
                "Item name column (for subfolder names)",
                value="_url",
                key="dl_tab_name_col",
                help="Column used to name each item's image subfolder (default: _url = use item URL)",
            )

        with opt_c3:
            dl_dedup = st.checkbox(
                "Skip duplicate images (MD5)",
                value=True,
                key="dl_tab_dedup",
                help="Identical images (same MD5 hash) are downloaded only once across all items",
            )
            st.markdown("<br>", unsafe_allow_html=True)
            _total_rows = 0
            try:
                _total_rows = sum(1 for _ in open(dl_csv_path, encoding="utf-8-sig")) - 1
            except Exception:
                pass
            if _total_rows:
                st.markdown(
                    f'<span style="color:#475569;font-size:12px">📄 {_total_rows:,} rows in CSV</span>',
                    unsafe_allow_html=True,
                )

        # Detected columns callout
        if _img_cols:
            st.markdown(
                f'<span style="color:#22c55e;font-size:12px">✓ Auto-detected image columns: '
                f'<code>{"</code>, <code>".join(_img_cols)}</code></span>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<span style="color:#fbbf24;font-size:12px">⚠ No image column auto-detected — '
                'enter the column name manually above.</span>',
                unsafe_allow_html=True,
            )

        # ── Step 3: Launch ───────────────────────────────────────────────────
        st.markdown('<div class="sf-section" style="margin-top:14px">Step 3 — Download</div>', unsafe_allow_html=True)

        launch_c1, launch_c2, launch_c3 = st.columns([2, 1, 1])

        with launch_c1:
            if st.button(
                "🖼️  Start Image Download",
                key="dl_tab_launch_btn",
                type="primary",
                use_container_width=True,
            ):
                cmd = [
                    sys.executable, "cli.py", "download",
                    str(dl_csv_path),
                    "--img-col",  dl_img_col_tab,
                    "--out-dir",  dl_out_dir_tab,
                    "--workers",  str(dl_workers),
                    "--name-col", dl_name_col,
                ]
                if dl_dedup:
                    pass  # dedup is ON by default in cli.py
                else:
                    cmd.append("--no-dedup")

                _env_dl = {**os.environ, "PYTHONUTF8": "1", "NO_COLOR": "1"}
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(Path(__file__).parent),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=_env_dl,
                )
                st.session_state["dl_tab_proc"]    = proc
                st.session_state["dl_tab_log"]     = []
                st.session_state["dl_tab_out_dir"] = dl_out_dir_tab
                st.success(
                    f"⚡ Download started — {dl_workers} threads → `{dl_out_dir_tab}`. "
                    "Watch the **Live Output** panel below, or switch to 🪵 **Logs** for full detail."
                )

        with launch_c2:
            if st.button("🔄  Refresh status", key="dl_tab_refresh", use_container_width=True):
                st.rerun()

        with launch_c3:
            # Quick link to open the output folder in Explorer (Windows)
            out_dir_disp = st.session_state.get("dl_tab_out_dir", dl_out_dir_tab)
            if st.button("📂  Open folder", key="dl_tab_open_folder", use_container_width=True,
                         help="Open the download output folder in Windows Explorer"):
                try:
                    subprocess.Popen(["explorer", str(Path(out_dir_disp).resolve())])
                except Exception:
                    st.info(f"Folder: `{out_dir_disp}`")

        # ── Live output log ──────────────────────────────────────────────────
        proc_dl = st.session_state.get("dl_tab_proc")
        if proc_dl is not None:
            st.markdown('<div class="sf-section" style="margin-top:14px">Live output</div>', unsafe_allow_html=True)

            # Drain any new stdout lines (non-blocking)
            new_lines: list[str] = []
            if proc_dl.stdout:
                import select as _select
                import platform as _platform
                # On Windows, select() doesn't work on pipes — use readline with a timeout trick
                try:
                    while True:
                        line = proc_dl.stdout.readline()
                        if not line:
                            break
                        new_lines.append(line.rstrip())
                except Exception:
                    pass

            log_lines = st.session_state.get("dl_tab_log", [])
            log_lines.extend(new_lines)
            st.session_state["dl_tab_log"] = log_lines[-200:]  # keep last 200 lines

            # Running / done indicator
            rc = proc_dl.poll()
            if rc is None:
                st.markdown(
                    '<span style="color:#60a5fa;font-size:12px">⟳ Download running…</span>',
                    unsafe_allow_html=True,
                )
            elif rc == 0:
                st.markdown(
                    '<span style="color:#22c55e;font-size:12px">✓ Download complete</span>',
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    f'<span style="color:#f87171;font-size:12px">✗ Exited with code {rc}</span>',
                    unsafe_allow_html=True,
                )

            if log_lines:
                def _colour_dl_line(l: str) -> str:
                    if "error" in l.lower() or "failed" in l.lower() or "✗" in l:
                        return f'<span style="color:#f87171">{l}</span>'
                    elif "skip" in l.lower() or "duplicate" in l.lower():
                        return f'<span style="color:#fbbf24">{l}</span>'
                    elif "downloaded" in l.lower() or "done" in l.lower() or "✓" in l:
                        return f'<span style="color:#22c55e">{l}</span>'
                    return f'<span style="color:#475569">{l}</span>'

                colourised_log = "\n".join(_colour_dl_line(l) for l in log_lines[-60:])
                st.markdown(f'<div class="sf-log">{colourised_log}</div>', unsafe_allow_html=True)

        # ── Downloaded files browser ─────────────────────────────────────────
        st.markdown('<div class="sf-section" style="margin-top:14px">Downloaded files</div>', unsafe_allow_html=True)

        browse_dir = Path(st.session_state.get("dl_tab_out_dir", dl_out_dir_tab))
        if not browse_dir.exists():
            st.markdown(
                '<span style="color:#475569;font-size:12px">Output folder does not exist yet — '
                'start a download first.</span>',
                unsafe_allow_html=True,
            )
        else:
            # Scan subfolders
            image_exts = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
            subfolders = sorted([d for d in browse_dir.iterdir() if d.is_dir()])
            all_images = [
                f for f in browse_dir.rglob("*")
                if f.is_file() and f.suffix.lower() in image_exts
            ]
            total_size_mb = sum(f.stat().st_size for f in all_images) / (1024 * 1024)

            # Summary strip
            sm1, sm2, sm3 = st.columns(3)
            sm1.metric("Items (subfolders)", len(subfolders))
            sm2.metric("Total images", len(all_images))
            sm3.metric("Total size", f"{total_size_mb:.1f} MB")

            # Zip download for entire output
            st.markdown("<br>", unsafe_allow_html=True)
            if all_images and st.button(
                "⬇ Download all as ZIP",
                key="dl_tab_zip_btn",
                help="Zips the entire output folder and downloads it",
            ):
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for img in all_images:
                        zf.write(img, img.relative_to(browse_dir))
                buf.seek(0)
                st.download_button(
                    "⬇ Click to save ZIP",
                    data=buf,
                    file_name=f"images_{browse_dir.name}.zip",
                    mime="application/zip",
                    key="dl_tab_zip_dl",
                )

            # Per-subfolder breakdown (collapsible)
            if subfolders:
                with st.expander(f"📂 Browse {len(subfolders)} item folder(s)", expanded=len(subfolders) <= 10):
                    for sf in subfolders[:100]:   # cap at 100 for perf
                        imgs_in_sf = [
                            f for f in sf.iterdir()
                            if f.is_file() and f.suffix.lower() in image_exts
                        ]
                        sf_col1, sf_col2 = st.columns([4, 1])
                        with sf_col1:
                            st.markdown(
                                f'<span style="color:#94a3b8;font-family:monospace;font-size:12px">'
                                f'📁 {sf.name}</span>'
                                f'<span style="color:#475569;font-size:11px"> — {len(imgs_in_sf)} image(s)</span>',
                                unsafe_allow_html=True,
                            )
                        with sf_col2:
                            if imgs_in_sf:
                                # Show a thumbnail of first image
                                st.image(str(imgs_in_sf[0]), width=60)
            elif all_images:
                # Images directly in root (flat layout)
                st.caption(f"{len(all_images)} images in root folder (flat layout)")


# ── Footer ───────────────────────────────────────────────────────────────────
st.markdown(
    '<div style="text-align:center;color:#1e293b;font-size:11px;margin-top:40px;padding-top:16px;'
    'border-top:1px solid #0f172a">ScrapeForge v1.0 · Local Mode · Data stays on your machine</div>',
    unsafe_allow_html=True,
)
