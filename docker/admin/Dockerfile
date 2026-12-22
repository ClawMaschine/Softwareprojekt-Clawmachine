# Admin-Web-UI (admin_server/): steuert die anderen Container über den Docker-Socket
# des Hosts und führt `manage`-Befehle aus. Build-Context ist das Repo-Root.
#
# Der Code selbst kommt NICHT ins Image: das Repo wird zur Laufzeit unter demselben
# Pfad wie auf dem Host eingehängt (siehe docker-compose.yml). So ist nach
# "Projekt aktualisieren" sofort der neue Code aktiv, und relative Bind-Mounts in
# docker-compose.yml zeigen auf dieselben Host-Pfade, egal wer docker compose aufruft.
# Im Image stecken nur Werkzeuge und Python-Abhängigkeiten.

# Docker-CLI mit compose- und buildx-Plugin (statisch gelinkt, läuft auch auf Debian)
FROM docker:cli AS docker-cli

FROM python:3.11-slim

# Repo-Besitzer auf dem Host (von manage in docker/.env eingetragen): unter ihm
# laufen git pull und Firmware-Builds, damit keine root-eigenen Dateien entstehen.
ARG ADMIN_UID=1000
ARG ADMIN_GID=1000

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    # venv außerhalb des eingehängten Repos (dessen .venv gehört dem Host)
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    HOME=/home/admin

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins

# git + ssh für "Projekt aktualisieren" (origin ist eine SSH-URL),
# libgl1/libglib2.0-0 weil opencv (Server-Abhängigkeit) sonst beim Import scheitert.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git openssh-client libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Benutzer mit der UID/GID des Repo-Besitzers. ssh verlangt einen Eintrag in
# /etc/passwd, eine bloße numerische UID reicht ihm nicht.
RUN groupadd --non-unique --gid "${ADMIN_GID}" admin \
    && useradd --non-unique --uid "${ADMIN_UID}" --gid "${ADMIN_GID}" --home-dir /home/admin --create-home admin

# Mit dev-Gruppe: manage braucht typer und rich.
COPY pyproject.toml uv.lock /tmp/clawmachine/
RUN cd /tmp/clawmachine && uv sync --frozen --no-install-project \
    && rm -rf /tmp/clawmachine && chmod -R a+rX /opt/venv

USER admin
# Das Repo gehört dem Host-Benutzer, git würde es sonst wegen abweichender
# Besitzer-Prüfung in Containern ("dubious ownership") ablehnen.
RUN git config --global --add safe.directory '*'

EXPOSE 8090
CMD ["python", "-m", "admin_server"]
