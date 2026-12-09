#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
unset PYTHONPATH PYTHONSTARTUP
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
sare_test_dir=$(mktemp -d)
trap 'rm -rf "$sare_test_dir"' EXIT
export SARE_DB_PATH="$sare_test_dir/test.db"
./.venv/bin/python -m pytest "$@"
