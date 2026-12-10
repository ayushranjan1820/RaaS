#!/usr/bin/env sh
# Start the whole RaaS application with one command (macOS / Linux / WSL).
#
#   ./run.sh              infrastructure in Docker; api, worker and web with hot reload
#   ./run.sh --live       the web app uses the real API instead of demo data
#   ./run.sh --no-infra   use the Postgres/Qdrant/Redis already configured in .env
#   ./run.sh --docker     everything in containers
#   ./run.sh stop         stop the infrastructure containers
#   ./run.sh --help       all options
#
# All logic lives in scripts/run.py; uv runs it on the Python pinned in .python-version and
# downloads that interpreter on first use.
set -eu

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required (it also installs Python $(cat .python-version)). Install it with:" >&2
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  exit 1
fi

exec uv run --no-project --python "$(cat .python-version)" python scripts/run.py "$@"
