Starte den MQTT-Broker via Docker Compose.

Führe aus: `docker compose -f docker/docker-compose.yml up -d mqtt-broker`
(alle Services inkl. Broker: `uv run manage start`)

Prüfe danach mit `docker compose -f docker/docker-compose.yml ps` ob der Container läuft und berichte den Status.
