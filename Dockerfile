# The base image by digest (multi-arch index): a rebuild gets the same OS packages; Dependabot proposes updates.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Security fixes released after the pinned base image (the CI Trivy scan fails on any fixable HIGH/CRITICAL).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Exact versions from the lock, every file checked against its hash (SECURITY.md).
COPY requirements.lock .
RUN pip install --require-hashes -r requirements.lock

# Run as an unprivileged user; data/ (the SQLite database) is the only writable place and a volume.
RUN useradd --create-home --uid 1000 app
ENV MODERATION_DB=/app/data/moderation.db
COPY --chown=app:app . .
RUN mkdir -p /app/data && chown app:app /app/data
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
# Without ADMIN_TOKEN(S) a random admin token is printed in the container log at start-up (docker logs).
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
