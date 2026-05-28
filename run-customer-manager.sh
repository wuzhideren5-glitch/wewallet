#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export HERMES_HOME="$ROOT/.hermes-customer-manager"

cd "$ROOT"
exec /Users/aoland/.hermes/hermes-agent/hermes "$@"

