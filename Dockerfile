# Gladiator v2: Linux container for benchmark / hosted environments.
#   docker build -t gladiator .
#   docker run --rm --env-file .env -v "$PWD/runs:/app/runs" gladiator \
#       match --suite suites/six_case_mvp.yaml --a openai:gpt-6-luna --b anthropic:claude-haiku-5-5 --max-usd 1
#
# BASE can be swapped for an organisation's approved image (e.g. one that trusts a
# corporate proxy certificate):  docker build --build-arg BASE=registry.example/python:3.12 .
#
# Both images are pinned by digest, so a build uses exactly the bytes that were reviewed (a tag such as 3.12-slim
# can be moved to new bytes at any time). Dependabot (.github/dependabot.yml) proposes the new digest when the
# image is rebuilt upstream, as a reviewed PR. The digests are each image's multi-platform index.
ARG BASE=python-base
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS python-base
FROM ghcr.io/astral-sh/uv:0.14@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
# BASE names the pinned stage above unless --build-arg BASE= swaps in another image; then that stage is skipped.
FROM ${BASE}

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1

WORKDIR /app
# Dependencies first (cached layer), exactly as pinned in uv.lock.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv sync --frozen --no-dev \
    && chmod -R a+rX /app \
    && useradd --create-home gladiator && mkdir -p runs && chown gladiator runs

ENV PATH="/app/.venv/bin:$PATH"
# The commit this image was built from, so every record it writes names the exact engine (an image has no .git
# directory to ask). CI sets it; a local build without it leaves records saying the commit is not known.
#   docker build --build-arg ENGINE_COMMIT=$(git rev-parse HEAD) -t gladiator .
ARG ENGINE_COMMIT=""
ENV GLADIATOR_ENGINE_COMMIT=${ENGINE_COMMIT}
# Never runs the engine as root: the entrypoint only makes a mounted folder writable, then drops to `gladiator`.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["--help"]
