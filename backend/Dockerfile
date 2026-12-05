
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app

# Install the same uv version used in development.
RUN python -m pip install --no-cache-dir "uv==0.12.17"

# Copy dependency metadata first for better build caching.
COPY pyproject.toml uv.lock README.md ./

# Install production dependencies without development dependencies.
RUN uv sync --locked --no-dev --no-install-project

# Copy application source code.
COPY app ./app

# Create a dedicated non-root runtime user.
RUN groupadd --system --gid 10001 supportflow \
    && useradd \
        --system \
        --uid 10001 \
        --gid supportflow \
        --home-dir /nonexistent \
        --shell /usr/sbin/nologin \
        supportflow \
    && mkdir -p /app/var/private-documents \
    && chown -R supportflow:supportflow /app /opt/venv

ENV PATH="/opt/venv/bin:$PATH"

USER 10001:10001

CMD ["python", "-m", "app.workers.knowledge_upload_archive_worker"]
