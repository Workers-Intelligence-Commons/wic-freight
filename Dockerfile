# The freight in a container (README.md, "With Docker"). Every image is named by its digest: to follow a newer one,
# change the version and the digest together.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS base
# bubblewrap is the sandbox the code of a request runs in
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

FROM base AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3.14 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_NO_CACHE=1
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src src
RUN uv sync --locked --no-dev --no-editable

# the tests, run in a container as confined as the service's (docker/test.sh)
FROM build AS test
RUN apt-get update && apt-get install -y --no-install-recommends procps && rm -rf /var/lib/apt/lists/*
RUN uv sync --locked
COPY . .
USER 10001:10001
ENTRYPOINT ["/app/.venv/bin/python", "-m", "pytest", "-p", "no:cacheprovider"]

FROM base AS service
COPY --from=build /app/.venv /app/.venv
COPY LICENSE ./
ENV PATH=/app/.venv/bin:$PATH FREIGHT_HOME=/data/home FREIGHT_TOKENS=/data/tokens
# a volume mounted there starts with this owner and these permissions
RUN install -d -m 700 -o 10001 -g 10001 /data
USER 10001:10001
VOLUME /data
EXPOSE 8002
HEALTHCHECK --interval=30s --timeout=20s --start-period=30s --start-interval=1s \
    CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8002/v1/health', timeout=15)"]
ENTRYPOINT ["freight"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8002"]
