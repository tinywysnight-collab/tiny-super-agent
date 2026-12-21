#!/bin/sh
set -eu
exec python3 scripts/release.py "$@"
