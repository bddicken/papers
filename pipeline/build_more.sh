#!/bin/sh
# Extra maps beyond computer science: one OpenAlex subfield each.
#   pipeline/build_more.sh
set -e
cd "$(dirname "$0")"
PY=../.venv/bin/python
build() { # name, subfield id, label
  $PY -u corpus.py --name "$1" --subfield "$2" --label "$3" --memory "${MEMORY:-8GB}"
  $PY -u layout.py --name "$1"
  $PY -u bake.py --name "$1"
  $PY -u lenses.py --name "$1"
}
build aero 2202 "Aerospace engineering"
build civil 2205 "Civil & structural engineering"
build biomed 2204 "Biomedical engineering"
build ee 2208 "Electrical & electronic engineering"
