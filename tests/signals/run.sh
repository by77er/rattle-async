#!/bin/bash
# Sends the program SIGINT and then SIGTERM, each once it says it waits, and checks what it says.
set -u
program="$1"
out="$(mktemp)"
"$program" > "$out" 2>&1 &
pid=$!
fail() { echo "FAILED: $1"; cat "$out"; kill -KILL "$pid" 2> /dev/null; exit 1; }
waits_for() {
    for _ in $(seq 200); do
        [ "$(grep -c '^waiting' "$out")" -ge "$1" ] && return 0
        kill -0 "$pid" 2> /dev/null || fail "the program ended before it waited ($1)"
        sleep 0.05
    done
    fail "the program didn't wait ($1)"
}
waits_for 1
sleep 0.3
grep -q '^got' "$out" && fail "a signal came that nobody sent"
kill -0 "$pid" 2> /dev/null || fail "the program ended with no signal"
kill -INT "$pid"
waits_for 2
# Two at once: the second waits, pending, for the next wait.
kill -TERM "$pid"
kill -INT "$pid"
wait "$pid"
code=$?
cat "$out"
[ "$code" -eq 0 ] || fail "it ended with $code"
grep -q '^all is well' "$out" || fail "it didn't finish"
