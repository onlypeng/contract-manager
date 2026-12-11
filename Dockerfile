# ---------- stage 1: build the Vue SPA ----------
FROM node:20-slim AS web-build
WORKDIR /web
COPY web/package.json web/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY web/ ./
RUN npm run build

# ---------- stage 2: python runtime ----------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# The SPA bundle is produced in stage 1; Flask serves it from web/dist.
COPY --from=web-build /web/dist ./web/dist
RUN mkdir -p /app/data /app/uploads

EXPOSE 8000

# SQLite + WAL: one worker is the safe default. Set SCHEDULER_ENABLED=0 on
# any additional workers so the daily reminder scan runs only once.
CMD ["gunicorn", "-w", "1", "-b", "0.0.0.0:8000", "--timeout", "120", "wsgi:app"]
