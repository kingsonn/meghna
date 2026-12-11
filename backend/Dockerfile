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
COPY backend/healthcheck.py ./healthcheck.py
COPY backend/entrypoint.sh ./entrypoint.sh
# app/config.py resolves the schema directory as <repo root>/supabase/migrations.
COPY supabase/migrations /supabase/migrations

# The recall model ships in the image. It used to download on the first turn that needed it — inside
# a live turn, into a home directory a new revision does not keep. Mirrors LOCAL_FILES in
# app/providers/embeddings.py; docker caches this layer, so it runs once per image build.
ENV EMBEDDING_MODEL_DIR=/opt/embeddings/e5-small
RUN mkdir -p "$EMBEDDING_MODEL_DIR" && python3 -c "\
import pathlib, urllib.request;\
base='https://huggingface.co/intfloat/multilingual-e5-small/resolve/main';\
files={'tokenizer.json':'tokenizer.json','model.onnx':'onnx/model_qint8_avx512_vnni.onnx','config.json':'config.json','tokenizer_config.json':'tokenizer_config.json'};\
d=pathlib.Path('$EMBEDDING_MODEL_DIR');\
[urllib.request.urlretrieve(f'{base}/{remote}', d/name) for name, remote in files.items()]" \
    && chmod -R a+rX "$EMBEDDING_MODEL_DIR"

# Windows checkouts save this script with CRLF; the shebang then points at /bin/sh\r.
RUN sed -i 's/\r$//' ./entrypoint.sh \
    && chmod +x ./entrypoint.sh \
    && useradd --create-home --uid 10001 meghna \
    && chown -R meghna:meghna /app

USER meghna
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD python3 ./healthcheck.py

ENTRYPOINT ["./entrypoint.sh"]
