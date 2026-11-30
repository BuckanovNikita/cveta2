#!/usr/bin/env bash
set -eu

run_id=${CVETA2_ACCEPTANCE_RUN_ID:-${CVETA2_STAND_RUN_ID:-}}
command=(uv run --locked python -m pytest --cov)
if [ -n "$run_id" ]; then
    command=(uv run --locked python -m tests.integration.lifecycle exec-reserved "$run_id" -- "${command[@]}")
fi
if [ -z "${CVETA2_ACCEPTANCE_RUN_DIR:-}" ]; then
    exec "${command[@]}" "$@"
fi

status=0
INTEGRATION_KEEP_DATA=0 "${command[@]}" -p tests.acceptance_report "$@" || status=$?
python3 scripts/acceptance.py test-exit "$status" || exit "$status"
exit "$status"
