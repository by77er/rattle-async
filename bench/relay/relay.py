#!/usr/bin/env python3
"""What it costs to pass bytes on, through a buffer or through a pipe that stays in Linux:

    bazel build //bench/relay && bench/relay/relay.py bazel-bin/bench/relay/relay [ROUNDS]

The relay has one processor and its peers have the others. Each row is a median, with the least and the most."""

import os
import socket
import statistics
import subprocess
import sys

WAYS = [("a buffer of 16 KB", 16384), ("a buffer of 64 KB", 65536), ("a pipe", 0)]
SECONDS = 2


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as it:
        return it.getsockname()[1]


def pinned(cores):
    return lambda: os.sched_setaffinity(0, cores)


def run(program, size, peers, cores):
    """MB per second, and the relay's processor time in ms for each GB."""
    port, target = str(free_port()), str(free_port())
    relay = subprocess.Popen([program, "relay", port, target, str(size)], stdout=subprocess.PIPE, preexec_fn=pinned(cores[:1]))
    relay.stdout.readline()
    load = subprocess.run([program, "load", port, target, str(peers), str(SECONDS)], capture_output=True, check=True, preexec_fn=pinned(cores[1:]))
    with open(f"/proc/{relay.pid}/stat") as file:
        fields = file.read().rsplit(")", 1)[1].split()
    relay.kill()
    relay.wait()
    speed = int(load.stdout)
    used = (int(fields[11]) + int(fields[12])) * 1000 / os.sysconf("SC_CLK_TCK")
    return speed, used / (speed * SECONDS / 1000)


def text(values):
    return f"{statistics.median(values):,.0f} ({min(values):,.0f} to {max(values):,.0f})"


def main():
    program, rounds = os.path.abspath(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 5
    cores = sorted(os.sched_getaffinity(0))
    print("| | Connections | MB per second | Processor time in ms for each GB |\n| --- | --- | --- | --- |")
    for peers in (1, 16):
        results = {name: [] for name, _ in WAYS}
        for _ in range(rounds):
            for name, size in WAYS:
                results[name].append(run(program, size, peers, cores))
        for name, runs in results.items():
            print(f"| {name} | {peers} | {text([speed for speed, _ in runs])} | {text([used for _, used in runs])} |", flush=True)


main()
