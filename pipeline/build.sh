#!/bin/sh
# Rebuild a map from the local OpenAlex mirror: corpus -> layout -> bake -> lenses.
#   pipeline/build.sh [cs|aero|civil|biomed|ee]        (default: cs)
set -e
cd "$(dirname "$0")"
NAME="${1:-cs}"
PY=../.venv/bin/python
case "$NAME" in
  aero)   set -- --subfield 2202 --label "Aerospace engineering" ;;
  civil)  set -- --subfield 2205 --label "Civil & structural engineering" ;;
  biomed) set -- --subfield 2204 --label "Biomedical engineering" ;;
  ee)     set -- --subfield 2208 --label "Electrical & electronic engineering" ;;
  *)      set --; MEMORY="${MEMORY:-10GB}" ;; # computer science
esac
$PY -u corpus.py --name "$NAME" --memory "${MEMORY:-8GB}" "$@"
$PY -u layout.py --name "$NAME"
$PY -u bake.py --name "$NAME"
$PY -u lenses.py --name "$NAME"
