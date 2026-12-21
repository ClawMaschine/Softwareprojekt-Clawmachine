#!/usr/bin/env bash
# Veraltet – Python-Abhängigkeiten verwaltet jetzt uv (pyproject.toml + uv.lock).
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
exec uv sync
