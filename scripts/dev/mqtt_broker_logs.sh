#!/usr/bin/env bash
# Veraltet – leitet weiter an: uv run manage logs mqtt-broker
set -euo pipefail
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/forward_to_manage.py" logs mqtt-broker "$@"
