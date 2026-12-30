#!/bin/sh
# Run in the container by scripts/test-linux.sh: check.sh plain|sanitize.
# /repo is the working tree, read-only; this tests a copy, with its uncommitted
# and untracked files.
set -e
git config --global safe.directory '*'
git clone -q /repo ~/cmdr
cd ~/cmdr
git -C /repo diff --binary HEAD | git apply --allow-empty
git -C /repo ls-files -o --exclude-standard -z | tar -C /repo --null -T - -cf - | tar -xf -
case $1 in
plain)
    make test
    make check-format BUILD_DIR=build-all
    ;;
sanitize)
    export CFLAGS='-fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer'
    export LDFLAGS=-fsanitize=address,undefined UBSAN_OPTIONS=print_stacktrace=1
    make check BUILD_DIR=build-asan BUILD_TYPE=Debug
    ;;
*) echo "usage: check.sh plain|sanitize" >&2; exit 2 ;;
esac
