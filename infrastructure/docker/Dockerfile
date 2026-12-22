# LiteBricks image. Build context is the repository root:
#   docker build -f infrastructure/docker/Dockerfile -t litebricks:local .

# ---- stage 1: build the UI (Node is build-time only) -------------------------------------------------
FROM node:22-alpine AS ui
WORKDIR /build/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web/ ./
# vite.config.ts writes to ../api/litebricks/ui/static
RUN npm run build

# ---- stage 2: python runtime -------------------------------------------------------------------------
FROM python:3.11-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    LITEBRICKS_HOME=/data

WORKDIR /app
COPY apps/api/pyproject.toml ./
COPY apps/api/litebricks/ ./litebricks/
COPY --from=ui /build/apps/api/litebricks/ui/static ./litebricks/ui/static
RUN pip install .
# Only the client: a worker with the Docker socket starts one container per notebook or task for its Python cells.
COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker

# Unprivileged user; /data holds the metastore, Delta tables, secret.key, admin_token and job logs.
RUN useradd --system --uid 10001 --create-home litebricks \
    && mkdir -p /data && chown litebricks:litebricks /data
USER litebricks
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

# Auth stays ON (never pass --no-auth here: it is refused on non-loopback hosts anyway).
ENTRYPOINT ["litebricks"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
