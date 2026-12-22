# The base image by tag and digest (CIS Docker Benchmark 4.2, NIST SP 800-190
# §4.1): Dependabot's docker ecosystem moves both together (issue #842).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

# Install system dependencies. Pango (which brings HarfBuzz) and the DejaVu
# fonts (Latin with Spanish, Greek, Cyrillic; sans, serif and mono) are what
# WeasyPrint needs to write the documentation pack as PDF (issue #694,
# docs/archive/design/PROJECT_DOCUMENTATION.md, "Export to DOCX and PDF"); they come
# from the distribution, so the image's SBOM and vulnerability scan cover them.
# HarfBuzz's subsetter (libharfbuzz-subset0) is left out on purpose: without it
# WeasyPrint subsets fonts with fontTools, the path validated with veraPDF and
# reproducible under SOURCE_DATE_EPOCH. Without these packages only the PDF
# export is unavailable, with the reason named.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    curl \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# Install Poetry
RUN curl -sSL https://install.python-poetry.org | python3 -
ENV PATH="/root/.local/bin:$PATH"

# Copy dependency manifests first for layer caching — code changes won't
# invalidate the pip install layer as long as these files don't change.
COPY pyproject.toml poetry.lock* /app/

# Install only production dependencies; skip dev extras and the root package
# itself (no installable package here, just application code).
RUN poetry config virtualenvs.create false \
    && poetry install --no-interaction --no-ansi --no-root --only main

# Copy only the application source trees needed at runtime.
# Avoids copying .git, node_modules, frontend/, docs/, tests/, etc.
COPY app/     /app/app/
COPY telemetry.py /app/telemetry.py
COPY alembic.ini /app/alembic.ini
COPY alembic/  /app/alembic/

EXPOSE 8000

# /app      — repo root (pyproject.toml, poetry.lock live here)
# /app/app  — FastAPI application package (routers, models, services, …)
ENV PYTHONPATH="/app:/app/app" \
    PYTHONDONTWRITEBYTECODE=1

# A fixed, unprivileged user (issue #842; CIS Docker Benchmark 4.1, NIST SP
# 800-190 §4.4). The code stays root-owned and read-only to it; it writes
# only the audit log's folder (AUDIT_LOG_PATH, the factory-logs volume, which
# a new volume copies with this owner) and its home. Kubernetes runs the same
# UID with a read-only root (deployment/k8s/backend.yaml).
RUN groupadd --system --gid 10001 fabrique \
    && useradd --system --uid 10001 --gid 10001 --home-dir /home/fabrique \
        --create-home --shell /usr/sbin/nologin fabrique \
    && mkdir -p /app/.factory/logs \
    && chown -R 10001:10001 /app/.factory
USER 10001:10001

# The schema first: the migrations to head (backend/alembic/), then the app,
# which refuses a database behind head. uvicorn's own X-Forwarded-For handling
# is off: the app decides which proxies to believe (TRUSTED_PROXY_IPS,
# security.TrustedProxyMiddleware), so there is one rule, not two. On SIGTERM
# open requests get 10 s to finish: a live stream never ends by itself, and
# without a limit the app's own shutdown would never run (docs/OPERATIONS.md,
# Stopping a backend).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --timeout-graceful-shutdown 10"]
