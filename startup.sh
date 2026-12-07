#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec python -m uvicorn app.main:app --app-dir backend --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}"
