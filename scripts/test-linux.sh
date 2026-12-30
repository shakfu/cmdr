#!/bin/sh
# Test the working tree on Linux, plain and with sanitizers, in two of Apple's
# containers: https://github.com/apple/container. Logs go to build-linux/.
cd "$(dirname "$0")/.." || exit 1
command -v container >/dev/null || { echo "test-linux: needs Apple's container" >&2; exit 1; }
container system status >/dev/null 2>&1 || { echo "test-linux: run container system start first" >&2; exit 1; }
mkdir -p build-linux

# Named by the Dockerfile's checksum, so a change to it builds a new image.
image=cmdr-test-linux:$(cksum < tests/linux/Dockerfile | cut -d ' ' -f 1)
if ! container image inspect "$image" >/dev/null 2>&1; then
    echo "Building $image"
    container builder status 2>/dev/null | grep -q running; idle=$?
    container build -t "$image" tests/linux > build-linux/image.log 2>&1; built=$?
    [ "$idle" = 0 ] || container builder stop # It would keep 2 GB.
    [ "$built" = 0 ] || { tail -20 build-linux/image.log; exit 1; }
fi

run() {
    container run --rm -u tester -c 4 -m 4G --mount "type=bind,source=$PWD,target=/repo,readonly" \
        "$image" sh /repo/tests/linux/check.sh "$1" > "build-linux/$1.log" 2>&1
}
run plain & plain=$!
run sanitize & sanitize=$!
wait $plain; plain=$?
wait $sanitize; sanitize=$?

for mode in plain sanitize; do
    eval "status=\$$mode"
    echo "== $mode: $([ "$status" = 0 ] && echo passed || echo "failed, status $status")"
    grep -E 'tests passed|\*\*\*(Failed|Skipped|Exception|Timeout)|^(FAIL|ERROR):|error:|Sanitizer:' "build-linux/$mode.log" | cut -c1-200
done
[ "$plain" = 0 ] && [ "$sanitize" = 0 ]
