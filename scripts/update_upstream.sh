#!/usr/bin/env bash
set -euo pipefail
device=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
exec python3 "$device/scripts/update_upstream.py" "$@"
