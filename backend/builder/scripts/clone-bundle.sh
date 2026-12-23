#!/bin/sh
# Checks out a repository from a git bundle on standard input, into /workspace/src.
# Used to build a local repository (tests, `python -m app.worker build-local`). The API has no
# way to select it: deployments from the dashboard always clone over HTTPS with clone.sh.
set -eu
export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null

mkdir -p /workspace/.home /workspace/.cache
rm -rf /workspace/src /workspace/.bundle
cat > /workspace/.bundle
git -c core.hooksPath=/dev/null -c advice.detachedHead=false \
    clone --quiet --no-checkout /workspace/.bundle /workspace/src
rm -f /workspace/.bundle
cd /workspace/src
git -c core.hooksPath=/dev/null -c advice.detachedHead=false checkout --quiet --detach HEAD

printf 'PWEB_COMMIT %s\n' "$(git log -1 --format=%H)"
printf 'PWEB_AUTHOR %s\n' "$(git log -1 --format=%an)"
printf 'PWEB_SUBJECT %s\n' "$(git log -1 --format=%s)"
