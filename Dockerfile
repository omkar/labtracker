# check=skip=JSONArgsRecommended
# The web app, with Tesseract for reading scanned reports.
# Runs anywhere that runs a container and sets PORT.
#
# Two images come from this file:
#   docker build .                  the app, which is what ships
#   docker build --target check .   the tools a pipeline runs the checks with

FROM python:3.12-slim-bookworm AS base

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src


# Ruff, mypy and pytest with everything the tests need, and git for the
# privacy test. It keeps no copy of the code: a pipeline mounts its
# checkout and runs the checks on that.
FROM base AS check

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
RUN pip install ".[dev]" \
    && pip uninstall -y labtracker \
    && rm -rf /app/*


# The app. Last, so a plain build makes this one.
FROM base AS app

RUN pip install .

RUN useradd --create-home --uid 10001 app
USER app

# The proxy headers let redirects keep https behind a load balancer.
ENV PORT=8080
EXPOSE 8080
CMD exec uvicorn labtracker.app:app --host 0.0.0.0 --port "$PORT" \
    --proxy-headers --forwarded-allow-ips "*"
