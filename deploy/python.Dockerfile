# syntax=docker/dockerfile:1
# api / worker / scheduler image (VPS deploy, ADR-002). Includes the Claude Code CLI for the Claude Runner and
# postgresql-client for backups. Log the CLI in once inside the worker: `docker compose exec worker claude` → /login
# (credentials persist in the `claude_home` volume). No API keys are used (ADR-001).
FROM python:3.12-slim
# Pinned (ADR-041): an unpinned install pulled 2.1.337, which declares Node >= 22 while this image has Node 20.
# Raise it deliberately: rebuild, run one `claude -p` in the new image, then recreate the containers.
ARG CLAUDE_CODE_VERSION=2.1.332
ENV UV_LINK_MODE=copy PYTHONUNBUFFERED=1 SIGNAL_RENDER_CHANNEL= PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DISABLE_AUTOUPDATER=1
# pg_dump/pg_restore must match the server major (16): newer clients emit settings PG16 rejects on restore.
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates gnupg nodejs npm \
 && install -d /usr/share/postgresql-common/pgdg \
 && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
 && . /etc/os-release \
 && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} \
 && pip install --no-cache-dir uv
WORKDIR /app
# Layer order matters on slow links (ADR-023): dependencies and Chromium only rebuild when the lockfile
# changes; a code change only re-copies source and re-installs the four workspace packages.
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/
COPY apps/api/pyproject.toml apps/api/
COPY apps/worker/pyproject.toml apps/worker/
COPY apps/scheduler/pyproject.toml apps/scheduler/
RUN --mount=type=cache,target=/root/.cache/uv     uv sync --frozen --all-packages --extra local-embeddings --no-dev --no-install-workspace
RUN for i in 1 2 3 4 5; do uv run --no-sync python -m playwright install --with-deps chromium && exit 0;       echo "chromium download retry $i"; sleep 10; done; exit 1
# Local models (embeddings + Ask re-ranker) are baked in: a runtime download into /tmp stalled the first request
# (onboarding returned 500) and was lost on every restart. Retries cover the slow link (ADR-023).
ENV FASTEMBED_CACHE_PATH=/opt/fastembed
RUN for i in 1 2 3 4 5; do uv run --no-sync python -c "from fastembed import TextEmbedding; from fastembed.rerank.cross_encoder import TextCrossEncoder; TextEmbedding('BAAI/bge-small-en-v1.5'); TextCrossEncoder('Xenova/ms-marco-MiniLM-L-6-v2')" && exit 0; echo "model download retry $i"; sleep 10; done; exit 1
COPY packages ./packages
COPY apps/api ./apps/api
COPY apps/worker ./apps/worker
COPY apps/scheduler ./apps/scheduler
COPY config ./config
COPY prompts ./prompts
COPY alembic.ini ./
RUN --mount=type=cache,target=/root/.cache/uv     uv sync --frozen --all-packages --extra local-embeddings --no-dev
# The claude_home volume inherits /home/signal/.claude's ownership when first created; a root-owned mount made
# `claude /login` unable to save credentials.
RUN useradd -m signal && mkdir -p /app/data /home/signal/.claude \
 && chown -R signal /app /ms-playwright /home/signal/.claude /opt/fastembed && chmod 700 /home/signal/.claude
USER signal
