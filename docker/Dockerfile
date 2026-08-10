# syntax=docker/dockerfile:1
#
# Multi-stage build for the ledgent API (app.main:app).
# billing_service has its own Dockerfile (docker/Dockerfile.billing) since
# it's a genuinely separate deployable service (see ADR-0018) — one image
# per service, not one image running two processes.
#
# Build from the repo root:
#   docker build -f docker/Dockerfile -t ledgent:latest .
#
# ---- builder ---------------------------------------------------------------
FROM python:3.12-slim AS builder

WORKDIR /build

# Compile deps into a self-contained venv so the runtime stage doesn't need
# gcc/build headers at all — smaller image, smaller attack surface.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# ---- runtime ----------------------------------------------------------------
FROM python:3.12-slim AS runtime

# Runtime metadata (not build args) — visible via `docker inspect`, useful
# for tying a running container back to the commit/CI run that built it.
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown
LABEL org.opencontainers.image.title="ledgent" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.source="https://github.com/"

# Non-root user: this is a policy-enforcement/write-capable service sitting
# in front of Salesforce and a billing system — running as root in the
# container buys nothing and widens blast radius if the process is ever
# compromised via a dependency CVE.
RUN groupadd --gid 1000 appuser \
    && useradd --uid 1000 --gid appuser --shell /bin/bash --create-home appuser

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY app ./app
COPY billing_service/models.py ./billing_service/models.py
# ^ app/integrations/billing_client.py imports billing_service.models for
#   shared Pydantic schemas — the API image needs that one module, not the
#   billing service's routes/store, which live in the separate billing image.
RUN touch billing_service/__init__.py && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# Render's health checks and Docker's own HEALTHCHECK both hit /health —
# cheap, no downstream calls, matches app/main.py's `ready` vs `health`
# split (ready checks config; health is pure liveness).
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health', timeout=2).status == 200 else 1)"

# $PORT is Render's convention (injected at runtime); default 8000 for local
# `docker run`. Shell form so the env var actually expands.
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
