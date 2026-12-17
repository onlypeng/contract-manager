# syntax=docker/dockerfile:1
# ---------- stage 1: build the Vue SPA (discarded from final image) ----------
FROM node:20-slim AS web-build
WORKDIR /web
COPY web/package.json web/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY web/ ./
RUN npm run build

# ---------- stage 2: slim python runtime ----------
# Alpine/musl is intentionally not used: PyMuPDF only ships musl wheels for
# x86_64 and Alpine's LibreOffice is a full desktop suite (no -nogui split),
# which makes headless Word->PDF fragile. Debian bookworm slim + glibc wheels
# + LibreOffice's headless -nogui packages gives the best size/fidelity trade.
FROM python:3.12-slim-bookworm AS runtime

ARG INSTALL_LIBREOFFICE=1
ARG APP_VERSION=0.0.0
LABEL org.opencontainers.image.title="contract-manager" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.source="https://github.com/onlypeng/contract-manager"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    PDF_CONVERTER=auto

WORKDIR /app

# LibreOffice (headless) prints filled DOCX faithfully; fonts are mandatory for
# Chinese text. Use the compact WenQuanYi Zen Hei CJK font (~16 MB vs ~90 MB
# for Noto CJK) plus Liberation for Latin metrics.
# INSTALL_LIBREOFFICE=0 builds a lite image (no office suite): pair it with
# GOTENBERG_URL (docker-compose.gotenberg.yml) or accept the built-in renderer.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      fontconfig \
      fonts-wqy-zenhei \
      fonts-liberation; \
    if [ "$INSTALL_LIBREOFFICE" = "1" ]; then \
      apt-get install -y --no-install-recommends libreoffice-writer-nogui; \
    fi; \
    fc-cache -f; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb \
      /usr/share/doc /usr/share/man /usr/share/info /usr/share/lintian

COPY requirements.txt ./
RUN pip install --no-cache-dir --no-compile -r requirements.txt

# ---- runtime baseline code (used only to bootstrap an empty code volume) ---
# Application code is NOT baked into the active path: it lives in versioned
# release folders under /app/data/releases (persistent volume), so upgrades
# can be applied from the admin UI ("系统升级") without rebuilding this image
# or re-downloading Python deps / LibreOffice / fonts.
COPY app ./baseline/app
COPY config.py wsgi.py VERSION approval_chains.json requirements.txt ./baseline/
COPY --from=web-build /web/dist ./baseline/web/dist
COPY deploy ./deploy
RUN rm -rf /app/baseline/app/__pycache__ \
    && mkdir -p /app/data /app/uploads \
    && chmod +x /app/deploy/docker-entrypoint.sh

ENV APP_BASELINE=/app/baseline \
    APP_RELEASES_DIR=/app/data/releases \
    APP_CURRENT_LINK=/app/current \
    UPGRADE_RESTART_FILE=/app/data/upgrade/restart.request \
    APP_UPGRADE_ENABLED=1 \
    DATABASE_PATH=/app/data/app.db \
    UPLOAD_FOLDER=/app/uploads \
    SCHEDULER_ENABLED=1

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/login', timeout=3)" || exit 1

# Entrypoint bootstraps the code volume on first run and runs a small
# supervisor that restarts gunicorn on the active release after upgrades.
# SQLite + WAL: one worker is the safe default. Set SCHEDULER_ENABLED=0 on
# any additional workers so the daily reminder scan runs only once.
ENTRYPOINT ["/app/deploy/docker-entrypoint.sh"]
