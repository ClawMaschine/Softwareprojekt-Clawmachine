#!/usr/bin/env bash
# Server-Setup (Ubuntu / Raspberry Pi OS): installiert uv und startet dann
#   uv run manage setup server [-y]
# Für lokale Entwicklung: scripts/setup/init_project.sh
set -euo pipefail

# shellcheck source=bootstrap_uv.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/bootstrap_uv.sh"

ensure_uv_installed
run_manage setup server "$@"
