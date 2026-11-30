#!/bin/sh
# Non-interactive harness for the upstream sensel-c examples.
# Usage: run_example.sh <binary> <required-marker>
# (CTest enforces the outer timeout; GNU timeout is not portable to macOS.)
#
# The examples block on getchar() in a waiter thread; feeding stdin from
# /dev/null makes it return EOF immediately, so streaming examples run one
# frame iteration and exit through their normal path. Exit 77 (CTest skip)
# when no device is present.
out=$("$1" < /dev/null 2>&1)
status=$?
printf '%s\n' "$out"
if printf '%s' "$out" | grep -q "No device found"; then
    exit 77
fi
if [ $status -ne 0 ]; then
    echo "example exited with status $status"
    exit 1
fi
if [ -n "$2" ] && ! printf '%s' "$out" | grep -q "$2"; then
    echo "missing expected output marker: $2"
    exit 1
fi

# Semantic output validation beyond marker presence: values printed by the
# examples must be numeric and within plausible bounds. This catches garbage
# decode (unit-scale mistakes, memory corruption) that a marker check passes.
if [ "$2" = "Total Force" ]; then
    bad=$(printf '%s\n' "$out" | awk '
        /Total Force/ {
            val = $NF + 0
            if ($NF !~ /^-?[0-9]+(\.[0-9]+)?$/ || val < 0 || val > 100000) {
                print "implausible force value: " $NF; bad=1; exit
            }
        }
        END { if (!bad) exit 0; else exit 1 }')
    if [ $? -ne 0 ]; then
        echo "force values outside plausible range [0, 100000]: $bad"
        exit 1
    fi
fi
exit 0
