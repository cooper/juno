#!/bin/sh
# Runs the checks: the integration tests (see test/run.sh).
set -eu
cd "$(dirname "$0")/.."
exec sh test/run.sh "$@"
