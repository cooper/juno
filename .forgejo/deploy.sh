#!/bin/sh
# Asks the deployment service at $DEPLOY_URL, with $DEPLOY_TOKEN, to put commit
# $SHA live, and prints its log. Used by the deploy job in ci.yml (every push
# to main, once the tests pass) and by deploy.yml (by hand). The service only
# takes the newest commit on main, and answers when the update is done.
# The token goes to curl on stdin, so it never shows up in a process list.
set -eu
if [ -z "${DEPLOY_URL:-}" ] || [ -z "${DEPLOY_TOKEN:-}" ]; then
    echo "Set the DEPLOY_URL and DEPLOY_TOKEN secrets first."
    exit 1
fi
out=$(mktemp)
code=$(printf 'header = "Authorization: Bearer %s"\n' "$DEPLOY_TOKEN" |
    curl -sS -K - -o "$out" -w '%{http_code}' --max-time 1700 \
        -X POST "$DEPLOY_URL" -H 'Content-Type: application/json' \
        -d "{\"sha\":\"$SHA\"}") || code=000
python3 -c '
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    print(d.get("log") or d.get("message") or d)
except Exception:
    print(open(sys.argv[1]).read())
' "$out"
rm -f "$out"
[ "$code" = 200 ]
