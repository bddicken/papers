#!/bin/sh
# Rebuild a map from the local OpenAlex mirror: corpus -> layout -> bake -> lenses.
#   pipeline/build.sh [name]        (default: cs)
set -e
cd "$(dirname "$0")"
NAME="${1:-cs}"
PY=../.venv/bin/python
$PY -u corpus.py --name "$NAME" --memory "${MEMORY:-10GB}"
$PY -u layout.py --name "$NAME"
$PY -u bake.py --name "$NAME"
$PY -u lenses.py --name "$NAME"
