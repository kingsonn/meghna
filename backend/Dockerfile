# Meghna API — FastAPI + SQLAlchemy + Pipecat, served by uvicorn.
# Build context is the repository root: docker compose builds this with `context: .`.

FROM python:3.12-slim-bookworm AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build
COPY backend/requirements.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt


FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8000

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY backend/app ./app
COPY backend/entrypoint.sh ./entrypoint.sh
# app/config.py resolves the schema directory as <repo root>/supabase/migrations.
COPY supabase/migrations /supabase/migrations

# Windows checkouts save this script with CRLF; the shebang then points at /bin/sh\r.
RUN sed -i 's/\r$//' ./entrypoint.sh \
    && chmod +x ./entrypoint.sh \
    && useradd --create-home --uid 10001 meghna \
    && chown -R meghna:meghna /app

USER meghna
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD python3 -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

ENTRYPOINT ["./entrypoint.sh"]
