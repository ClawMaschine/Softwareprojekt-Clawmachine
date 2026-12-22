# Kamera-Emulator (python_server/emulated_esp/camera.py): ersetzt die ESP32-CAM durch
# die Webcam des Rechners, auf dem der Container läuft. Build-Context ist das Repo-Root.
# Gestartet wird er per `uv run manage camera-emulator start`, NICHT mit den Server-Services.

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# libgl1/libglib2.0-0: braucht opencv beim Import; iproute2: Kamera-IP setzen;
# iw: prüfen, mit welchem WLAN der Rechner verbunden ist; arping: andere Geräte
# sofort auf die neue MAC-Adresse der Kamera-IP umstellen; v4l-utils: Webcam-Einstellungen.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 iproute2 iw iputils-arping v4l-utils \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY python_server/ ./python_server/
COPY config.ini ./config.ini

CMD ["/app/.venv/bin/python", "-m", "python_server.emulated_esp.camera"]
