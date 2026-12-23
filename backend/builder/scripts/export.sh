#!/bin/sh
# Writes the build output as an uncompressed tar on standard output.
# Arguments: APP_FOLDER OUTPUT_FOLDER, both relative.
#
# Refuses an output folder that is a symbolic link or resolves outside /workspace/src, so a
# build cannot make the platform package files from elsewhere. tar stores symbolic links as
# links and never follows them; the worker then drops every link and checks every name again.
# Hard links are stored as the files they are (--hard-dereference): they cannot leave the
# workspace's file system, and otherwise one of two linked files would arrive as a link.
set -eu
fail() {
  echo "PWEB_EXPORT_ERROR $1" >&2
  exit 3
}

source=$(realpath /workspace/src)
app=$(realpath -e -- "$source/$1" 2>/dev/null) || fail missing_app
case "$app/" in "$source"/*) ;; *) fail app_outside ;; esac

if [ "$2" = "." ]; then target=$app; else target=$app/$2; fi
[ -L "$target" ] && fail output_symlink
[ -e "$target" ] || fail output_missing
[ -d "$target" ] || fail output_not_directory
output=$(realpath -e -- "$target") || fail output_missing
case "$output/" in "$source"/*) ;; *) fail output_outside ;; esac

cd "$output"
exec tar --create --file=- --format=posix --numeric-owner --owner=0 --group=0 \
    --sort=name --hard-dereference --exclude-vcs --exclude=./node_modules .
