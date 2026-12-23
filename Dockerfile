# Multi-stage single-container deployment for Zephaniah (React HUD + FastAPI WebSocket backend)
FROM node:22-slim AS hud-builder
WORKDIR /app/hud
COPY hud/package.json hud/package-lock.json ./
RUN npm ci
COPY hud/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ZEPHANIAH_HOST=0.0.0.0 \
    ZEPHANIAH_PORT=8420 \
    ZEPHANIAH_WAKEWORD_ENGINE=browser \
    ZEPHANIAH_AUDIO_ENABLED=false

RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY scripts/ ./scripts/
COPY .env.example ./
COPY --from=hud-builder /app/hud/dist ./hud/dist

RUN mkdir -p /app/data
EXPOSE 8420

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8420} --proxy-headers --forwarded-allow-ips='*'"]
