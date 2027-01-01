#!/bin/bash
# Non-interactive packaging for an isolated macOS checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${MARBLE_INPUTS:?Set MARBLE_INPUTS to the provisioned resource directory}"
export MARBLE_OUTPUT="${MARBLE_OUTPUT:-$PWD/out}"
export PYTHONHASHSEED=0
./marble doctor --full
./marble build
