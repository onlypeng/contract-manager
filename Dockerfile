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

COPY . .
# The SPA bundle is produced in stage 1; Flask serves it from web/dist.
COPY --from=web-build /web/dist ./web/dist
RUN rm -rf /app/web/src /app/.github /app/tests /app/README.md \
      /app/docker-compose*.yml /app/Dockerfile /app/.dockerignore \
    && mkdir -p /app/data /app/uploads

EXPOSE 8000

# SQLite + WAL: one worker is the safe default. Set SCHEDULER_ENABLED=0 on
# any additional workers so the daily reminder scan runs only once.
CMD ["gunicorn", "-w", "1", "-b", "0.0.0.0:8000", "--timeout", "120", "wsgi:app"]
