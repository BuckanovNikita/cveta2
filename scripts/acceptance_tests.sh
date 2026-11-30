#!/usr/bin/env bash
set -eu

if [ -z "${CVETA2_ACCEPTANCE_RUN_DIR:-}" ]; then
    exec uv run --locked pytest --cov "$@"
fi

status=0
INTEGRATION_KEEP_DATA=0 uv run --locked python -m pytest -p tests.acceptance_report --cov "$@" || status=$?
python3 scripts/acceptance.py test-exit "$status"
exit "$status"
