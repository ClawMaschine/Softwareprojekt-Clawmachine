#!/usr/bin/env bash
# Veraltet – leitet weiter an: uv run manage setup hotspot --uninstall
set -euo pipefail
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/forward_to_manage.py" setup hotspot --uninstall "$@"
