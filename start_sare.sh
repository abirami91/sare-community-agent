#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
host=127.0.0.1
if [[ ${1:-} == --lan ]]; then host=0.0.0.0; elif [[ $# -gt 0 ]]; then echo 'Usage: ./start_sare.sh [--lan]' >&2; exit 2; fi
python_bin=python3
if [[ -x .venv/bin/python ]]; then python_bin=.venv/bin/python; fi
tls_args=()
if [[ -n ${SARE_TLS_CERTFILE:-} || -n ${SARE_TLS_KEYFILE:-} ]]; then
  if [[ -z ${SARE_TLS_CERTFILE:-} || -z ${SARE_TLS_KEYFILE:-} ]]; then
    echo 'Set both SARE_TLS_CERTFILE and SARE_TLS_KEYFILE for HTTPS.' >&2
    exit 2
  fi
  tls_args=(--ssl-certfile "$SARE_TLS_CERTFILE" --ssl-keyfile "$SARE_TLS_KEYFILE")
fi
exec "$python_bin" -m uvicorn app.main:app --host "$host" --port "${SARE_PORT:-8000}" --no-access-log "${tls_args[@]}"
