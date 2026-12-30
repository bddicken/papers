#!/bin/sh
# Extra maps beyond computer science: one OpenAlex subfield each.
#   pipeline/build_more.sh
set -e
cd "$(dirname "$0")"
for name in aero civil biomed ee; do
  ./build.sh "$name"
done
