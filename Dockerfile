# check=skip=JSONArgsRecommended
# The web app, with Tesseract for reading scanned reports.
# Runs anywhere that runs a container and sets PORT.
FROM python:3.12-slim-bookworm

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
RUN pip install .

RUN useradd --create-home --uid 10001 app
USER app

# The proxy headers let redirects keep https behind a load balancer.
ENV PORT=8080
EXPOSE 8080
CMD exec uvicorn labtracker.app:app --host 0.0.0.0 --port "$PORT" \
    --proxy-headers --forwarded-allow-ips "*"
