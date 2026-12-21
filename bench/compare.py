#!/usr/bin/env python3
"""Runs the same work on this runtime and on Tokio, and prints a table for the README.

Usage, from the repository's root:  bench/compare.py [threads] [rounds] [more=path/to/another/bench ...]
Build both first:
  bazel build //bench:bench
  (cd bench/tokio && cargo build --release)
The programs take turns, so that other work on the computer disturbs each about as much. A round counts only if the
computer was quiet before and after it: other programs used at most a fifth of the processor. The table has medians.
"""

import os
import pathlib
import statistics
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROWS = [
    ("spawn", "Start, run and join a task", "ns"),
    ("yield_one", "One task wakes itself and is polled", "ns"),
    ("yield_many", "The same, with 1,000 tasks", "ns"),
    ("ping_one", "Message there and back, 1 pair of tasks", "ns"),
    ("ping_many", "Message there and back, 64 pairs", "ns"),
    ("even", "Even work from one task, time over the ideal", "%"),
    ("uneven", "Uneven work from one task, time over the ideal", "%"),
    ("tcp_1", "TCP round trip, 1 client", "us"),
    ("tcp_32", "TCP round trip, 32 clients, per trip", "us"),
    ("tcp_100", "TCP round trip, 100 clients, per trip", "us"),
]


# The part of the processor that other programs may use.
QUIET = 0.2


def busy():
    """The part of the processor time that is in use, in the whole Linux system."""
    def read():
        numbers = [int(it) for it in pathlib.Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
        return sum(numbers), numbers[3] + numbers[4]
    (all_1, idle_1), _, (all_2, idle_2) = read(), time.sleep(1), read()
    return 1 - (idle_2 - idle_1) / (all_2 - all_1)


def shown(value, unit):
    if unit == "us":
        return f"{value / 1000:.1f} µs"
    return f"{value - 100:+.0f} %" if unit == "%" else f"{value:,.0f} ns"


def main():
    numbers = [it for it in sys.argv[1:] if "=" not in it]
    threads = numbers[0] if numbers else "4"
    rounds = int(numbers[1]) if len(numbers) > 1 else 7
    programs = {"rattle-async": ROOT / "bazel-bin/bench/bench", "Tokio": ROOT / "bench/tokio/target/release/bench_tokio"}
    programs.update(it.split("=", 1) for it in sys.argv[1:] if "=" in it)
    results = {name: {} for name in programs}
    loads, dropped, before = [], 0, busy()
    while len(loads) < rounds:
        while before > QUIET:
            time.sleep(2)
            before = busy()
        new = {}
        for name, path in programs.items():
            output = subprocess.run([path, threads], text=True, capture_output=True, timeout=120, check=True).stdout
            if "FAILED" in output:
                sys.exit(f"{name}: {output}")
            for line in output.splitlines():
                test, value = line.split("\t")
                new[name, test] = int(value)
        after = busy()
        if after <= QUIET:
            loads.append(max(before, after))
            for (name, test), value in new.items():
                results[name].setdefault(test, []).append(value)
        else:
            dropped += 1
        before = after
    print(f"{threads} threads, {rounds} rounds, {os.cpu_count()} logical processors; "
          f"other programs used {min(loads):.0%} to {max(loads):.0%} of the processor, and {dropped} rounds with more were dropped")
    print("\n| | " + " | ".join(programs) + " |\n| --- |" + " --- |" * len(programs))
    for test, text, unit in ROWS:
        cells = []
        for name in programs:
            values = results[name][test]
            cells.append(f"{shown(statistics.median(values), unit)} ({shown(min(values), unit)} to {shown(max(values), unit)})")
        print(f"| {text} | " + " | ".join(cells) + " |")


main()
