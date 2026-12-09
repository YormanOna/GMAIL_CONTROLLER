# syntax=docker/dockerfile:1

# ==============================================================================
# Etapa 1: Build del frontend React + Vite (Node 22 requerido por Vite 8)
# ==============================================================================
FROM node:22-alpine AS frontend-builder

WORKDIR /build/front

# Cache de dependencias antes de copiar el codigo fuente
COPY front/package.json front/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY front/ ./
# El cliente HTTP del frontend usa rutas relativas (/api/*) sobre el mismo origen
RUN npm run build

# ==============================================================================
# Etapa 2: Runtime Python slim (FastAPI + SQLite + archivos estaticos del front)
# ==============================================================================
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/app \
    PORT=8080 \
    FINTRACK_HOST=0.0.0.0 \
    FINTRACK_DATA_DIR=/data \
    FINTRACK_DB_PATH=/data/fintrack.db \
    FINTRACK_CREDENTIALS_DIR=/data/credentials \
    FINTRACK_CREDENTIALS_PATH=/data/credentials/credentials.json \
    FINTRACK_TOKEN_PATH=/data/credentials/token.json \
    FINTRACK_LOCAL_TOKEN_FILE=/data/.local_api_token \
    FINTRACK_STATIC_DIR=/app/front/dist

WORKDIR /app

# Cache de dependencias Python
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copiar backend y build estatico del frontend
COPY app ./app
COPY --from=frontend-builder /build/front/dist ./front/dist

# Usuario no root y directorio persistente (montar Railway Volume en /data)
RUN addgroup --system --gid 10001 fintrack \
    && adduser --system --uid 10001 --ingroup fintrack --home /home/fintrack fintrack \
    && mkdir -p /data /data/credentials \
    && chown -R fintrack:fintrack /app /data

USER fintrack

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; p = os.environ.get('PORT', '8080'); urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health', timeout=4)"

CMD ["python", "/app/app/api/main.py"]
