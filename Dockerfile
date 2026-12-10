# check=skip=JSONArgsRecommended
# The web app, with Tesseract for reading scanned reports.
# Runs anywhere that runs a container and sets PORT.
#
# Two images come from this file:
#   docker build .                  the app, which is what ships
#   docker build --target check .   the tools a pipeline runs the checks with

# The pipeline passes the Python version it was asked for. A plain build
# gets this one.
ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim-bookworm AS base

# Take Debian's security fixes that are newer than the base image, then
# add Tesseract. Without the upgrade, the image scan fails on packages
# the base image shipped before their fixes came out.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
# The locked packages the app runs on. They go in before the code, so a
# change to the code doesn't install them again.
COPY requirements.txt ./
RUN pip install -r requirements.txt


# Ruff, mypy and pytest with everything the tests need, and git for the
# privacy test. It keeps no copy of the code: a pipeline mounts its
# checkout and runs the checks on that.
FROM base AS check

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
# The dev tools pyproject.toml names, beside the locked packages and held
# to their versions. Only a change to the dependencies builds this again.
COPY pyproject.toml ./
RUN python -c "import tomllib; print(*tomllib.load(open('pyproject.toml', 'rb'))['project']['optional-dependencies']['dev'], sep='\n')" > /tmp/dev.txt \
    && pip install -c requirements.txt -r /tmp/dev.txt \
    && rm -rf /app/* /tmp/dev.txt


# The app. Last, so a plain build makes this one.
FROM base AS app

# The app itself with nothing else: its packages are already here, at
# the locked versions. "pip check" fails the build if pyproject.toml
# asks for something the lock file doesn't have.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-deps . \
    && pip check

RUN useradd --create-home --uid 10001 app
USER app

# The proxy headers let redirects keep https behind a load balancer.
ENV PORT=8080
EXPOSE 8080
CMD exec uvicorn labtracker.app:app --host 0.0.0.0 --port "$PORT" \
    --proxy-headers --forwarded-allow-ips "*"
