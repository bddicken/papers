#!/bin/sh
# Build the web app if needed and serve every built map on http://localhost:4600
set -e
cd "$(dirname "$0")"
if [ ! -f web/dist/index.html ] || [ -n "$(find web/src web/index.html -newer web/dist/index.html 2>/dev/null | head -1)" ]; then
  (cd web && bun install --silent && bun run build)
fi
exec bun server/index.ts
