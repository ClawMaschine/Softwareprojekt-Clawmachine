# Build-Context ist das Repo-Root (gesetzt in docker-compose.yml)

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    # Das Image-Python nutzen statt eines von uv heruntergeladenen
    UV_PYTHON_DOWNLOADS=never

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# opencv-python-headless dlopen't diese Libs zur Laufzeit trotz "headless" —
# ohne sie schlägt "import cv2" im Container mit ImportError fehl.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Erst nur die Abhängigkeiten (eigener Layer, bleibt bei Code-Änderungen gecacht).
# --no-dev: typer/rich (nur für `manage`) kommen nicht ins Image.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY python_server/ ./python_server/
COPY config.ini ./config.ini

# HTTP-Port für den Kamera-MJPEG-Stream (siehe [camera] in config.ini)
EXPOSE 8000

# Projekt ist nicht installiert, sondern liegt in /app — python -m findet es im WORKDIR
CMD ["/app/.venv/bin/python", "-m", "python_server"]
