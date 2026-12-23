#!/bin/sh
# Deploys the latest commit of a local git repository to a PWeb project (macOS, Linux).
# Usage: sh scripts/deploy-local.sh PROJECT [PATH] [production|preview]
# See scripts/deploy-local.ps1 for what it does.
set -eu
project=${1:?Usage: deploy-local.sh PROJECT [PATH] [production|preview]}
path=${2:-.}
environment=${3:-production}
case "$project" in *[!a-z0-9-]*|"") echo "That is not a project slug: $project" >&2; exit 1 ;; esac
commit=$(git -C "$path" rev-parse --short HEAD)
bundle="${TMPDIR:-/tmp}/pweb-$project-$commit-$$.bundle"
trap 'rm -f "$bundle"' EXIT
git -C "$path" bundle create "$bundle" HEAD 2>/dev/null
cd "$(dirname "$0")/.."
echo "Deploying $commit ($(git -C "$path" log -1 --format=%s)) to $project ($environment)"
status=0
docker compose exec -T worker python -m app.worker build-local --project "$project" \
  --bundle - --environment "$environment" < "$bundle" || status=$?
exit $status
