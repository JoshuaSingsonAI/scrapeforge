FROM python:3.11-slim

# ── System dependencies for Scrapling/Playwright/Chromium ────────────────────
# Chromium needs fonts, libgobject, nss, X libs, etc.
RUN apt-get update && apt-get install -y --no-install-recommends \
    # Core
    curl wget ca-certificates gnupg \
    # Chromium runtime
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 \
    libcups2 libdrm2 libdbus-1-3 libexpat1 libxcb1 \
    libxkbcommon0 libx11-6 libxcomposite1 libxdamage1 \
    libxext6 libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 \
    libcairo2 libasound2 libatspi2.0-0 libglib2.0-0 \
    # Fonts (needed for screenshot/text rendering)
    fonts-liberation fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# ── Python dependencies (cached layer — only re-runs if requirements change) ──
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ── Scrapling browser + fingerprint assets ────────────────────────────────────
# This downloads Camoufox (stealthy), Playwright Chromium (dynamic), and
# fingerprint database. ~400-600 MB — kept in a separate layer for Docker cache.
RUN scrapling install --no-input || true

# ── Application source ────────────────────────────────────────────────────────
COPY . .

# Ensure data / logs directories exist inside image (volumes override at runtime)
RUN mkdir -p /app/data /app/logs /app/configs

# ── Runtime config ────────────────────────────────────────────────────────────
# Force UTF-8 output so Rich/typer doesn't produce encoding errors in logs
ENV PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    NO_COLOR=1

# Data + logs are mounted as volumes by docker-compose.yml
VOLUME ["/app/data", "/app/logs"]

# Default: show help. Override with:
#   docker compose run scrapeforge run configs/1stdibs.json --url "https://..."
ENTRYPOINT ["python", "cli.py"]
CMD ["--help"]
