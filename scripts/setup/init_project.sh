#!/usr/bin/env bash
# Lokale Entwicklungsumgebung einrichten: installiert uv und startet dann
#   uv run manage setup dev [-y]
# Für Server-Setup: scripts/setup/setup_server.sh
set -euo pipefail

# shellcheck source=bootstrap_uv.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/bootstrap_uv.sh"

ensure_uv_installed
run_manage setup dev "$@"
