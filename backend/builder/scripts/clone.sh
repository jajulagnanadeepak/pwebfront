#!/bin/sh
# Fetches one commit of a repository into /workspace/src over HTTPS.
# Arguments: URL BRANCH [COMMIT]. With COMMIT, exactly that commit is fetched when the host
# allows it; otherwise the branch's latest commit.
#
# A token, if any, is in PWEB_GIT_TOKEN. Git asks for it through a credential helper, so it
# is never written to a file, a URL or a command line, and .git/config holds no credential.
set -eu
url=$1
branch=$2
commit=${3:-}

export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
helper='!f() { test "$1" = get && test -n "${PWEB_GIT_TOKEN:-}" && printf "username=x-access-token\npassword=%s\n" "$PWEB_GIT_TOKEN"; }; f'

git_() {
  git -c credential.helper= -c "credential.helper=$helper" \
      -c protocol.allow=never -c protocol.https.allow=always \
      -c core.hooksPath=/dev/null -c core.fsmonitor=false -c submodule.recurse=false \
      -c http.followRedirects=initial -c advice.detachedHead=false "$@"
}

mkdir -p /workspace/.home /workspace/.cache
rm -rf /workspace/src
git_ init --quiet /workspace/src
cd /workspace/src
git_ remote add origin "$url"

fetched=""
if [ -n "$commit" ]; then
  if git_ fetch --depth=1 --no-tags --no-recurse-submodules origin "$commit" 2>/dev/null; then
    fetched=commit
  else
    echo "This host does not serve single commits. Fetching the branch instead."
  fi
fi
if [ -z "$fetched" ]; then
  git_ fetch --depth=1 --no-tags --no-recurse-submodules origin "refs/heads/$branch"
fi
git_ checkout --quiet --detach FETCH_HEAD
unset PWEB_GIT_TOKEN

printf 'PWEB_COMMIT %s\n' "$(git log -1 --format=%H)"
printf 'PWEB_AUTHOR %s\n' "$(git log -1 --format=%an)"
printf 'PWEB_SUBJECT %s\n' "$(git log -1 --format=%s)"
