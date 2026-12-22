#!/usr/bin/env python3
"""Says where the time of each benchmark goes, in this runtime and in Tokio, step by step.

Usage, from the repository's root:  bench/explain.py [threads] [rounds] [--samples] [--calls] [name ...] [label=path ...]
Build first: //bench:bench, bench/tokio, and for --calls bench/syscalls (cargo build --release in each).

For each benchmark it runs each program alone on it, at two lengths, in turns. The difference between the two runs is
the cost of the extra operations, so starting, the first steps and exiting drop out. It prints medians per operation:
  wall     the time that passed
  user     processor time in the program, on all threads
  kernel   processor time in Linux on its behalf, such as system calls and waking threads
  waits    times a thread gave up the processor, mostly to sleep; forced, when Linux took it away
  allocs   allocations, and their bytes
With --samples it also splits `user` into steps: perf samples the processor 20,000 times a second (WSL has no hardware
counters), and bench/steps.txt says which functions belong to which step. Tokio inlines more, so its steps are coarser.
With --calls it counts system calls under ptrace, which slows the program, so counts of waits and wakes are rough.
The TCP benchmarks' clients are threads of the same program, so their costs count too, the same in both.
"""

import pathlib
import re
import statistics
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROGRAMS = {"ours": ROOT / "bazel-bin/bench/bench", "Tokio": ROOT / "bench/tokio/target/release/bench_tokio"}
# The two lengths of each, as scales of the usual benchmark.
SCALES = {"spawn": (2, 4), "yield_one": (4, 8), "yield_many": (10, 20), "ping_one": (10, 20), "ping_many": (10, 20),
          "tcp_1": (1, 2), "tcp_32": (1, 2), "tcp_100": (1, 2)}
METRICS = ["wall", "user", "kernel", "waits", "forced", "allocs", "bytes"]


def run(program, threads, name, scale, prefix=()):
    out = subprocess.run([*prefix, str(program), threads, name, str(scale)], capture_output=True, text=True, timeout=300)
    fields = out.stdout.split()
    return [int(it) for it in fields[1:9]], out.stderr


def per_operation(short, long):
    operations = long[0] - short[0]
    return [(b - a) / operations for a, b in zip(short[1:], long[1:])]


def shown(metric, value):
    if metric in ("wall", "user", "kernel"):
        return f"{value:,.0f} ns"
    if metric == "bytes":
        return f"{value:,.0f} B"
    return f"{value:.2f}"


def load_steps():
    """Lines of `program step regex`, tried in order. A function that none matches is `other`."""
    steps = []
    for line in (ROOT / "bench/steps.txt").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            program, step, pattern = line.split(None, 2)
            steps.append((program, step, re.compile(pattern)))
    return steps


def sampled(program, label, threads, name, scale, steps):
    data = f"/tmp/explain-{label}.data" if not pathlib.Path("/dev/shm").exists() else f"/dev/shm/explain-{label}.data"
    subprocess.run(["perf", "record", "-q", "-e", "cpu-clock", "-F", "20000", "-o", data, "--", str(program), threads,
                    name, str(scale)], capture_output=True, timeout=300)
    report = subprocess.run(["perf", "report", "-i", data, "--no-children", "--sort", "sym", "--stdio"],
                            capture_output=True, text=True).stdout
    pathlib.Path(data).unlink(missing_ok=True)
    shares = {}
    for line in report.splitlines():
        found = re.match(r"\s*([\d.]+)%\s+\[\.\]\s+(\S+)", line)
        if not found:
            continue
        share, symbol = float(found.group(1)), found.group(2)
        step = next((step for who, step, pattern in steps if who in (label, "both") and pattern.search(symbol)), "other")
        shares[step] = shares.get(step, 0) + share / 100
    return shares


def main():
    # More programs to compare, as name=path: other builds of this benchmark.
    PROGRAMS.update(it.split("=", 1) for it in sys.argv[1:] if "=" in it and not it.startswith("--"))
    words = [it for it in sys.argv[1:] if not it.startswith("--") and "=" not in it]
    numbers = [it for it in words if it.isdigit()]
    threads = numbers[0] if numbers else "4"
    rounds = int(numbers[1]) if len(numbers) > 1 else 5
    names = [it for it in words if not it.isdigit()] or list(SCALES)
    steps = load_steps() if "--samples" in sys.argv else None
    for name in names:
        short_scale, long_scale = SCALES[name]
        results = {label: [] for label in PROGRAMS}
        for _ in range(rounds):
            for label, program in PROGRAMS.items():
                short, _ = run(program, threads, name, short_scale)
                long, _ = run(program, threads, name, long_scale)
                results[label].append(per_operation(short, long))
        medians = {label: [statistics.median(it[index] for it in rows) for index in range(len(METRICS))]
                   for label, rows in results.items()}
        print(f"\n## {name}, {threads} threads, medians of {rounds}, per operation\n")
        others = [it for it in PROGRAMS if it not in ("ours", "Tokio")]
        print("| | ours | Tokio | difference |" + "".join(f" {it} |" for it in others))
        print("| --- | --- | --- | --- |" + " --- |" * len(others))
        for index, metric in enumerate(METRICS):
            ours, tokio = medians["ours"][index], medians["Tokio"][index]
            print(f"| {metric} | {shown(metric, ours)} | {shown(metric, tokio)} | {shown(metric, ours - tokio)} |"
                  + "".join(f" {shown(metric, medians[it][index])} |" for it in others))
        if steps is not None:
            shares = {label: sampled(PROGRAMS[label], label, threads, name, long_scale, steps) for label in ("ours", "Tokio")}
            print(f"\nUser time by step, from samples (ns per operation):\n")
            print("| step | ours | Tokio | difference |\n| --- | --- | --- | --- |")
            names_of_steps = sorted(set(shares["ours"]) | set(shares["Tokio"]),
                                    key=lambda it: -(shares["ours"].get(it, 0) * medians["ours"][1]))
            for step in names_of_steps:
                ours = shares["ours"].get(step, 0) * medians["ours"][1]
                tokio = shares["Tokio"].get(step, 0) * medians["Tokio"][1]
                print(f"| {step} | {ours:,.0f} | {tokio:,.0f} | {ours - tokio:+,.0f} |")
        if "--calls" in sys.argv:
            counter = ROOT / "bench/syscalls/target/release/syscalls"
            print(f"\nSystem calls per operation, under ptrace (rough for waits and wakes):\n")
            calls = {}
            for label in ("ours", "Tokio"):
                program = PROGRAMS[label]
                short, short_err = run(program, threads, name, short_scale, (counter,))
                long, long_err = run(program, threads, name, long_scale, (counter,))
                counts = lambda text: {it.split()[1]: int(it.split()[0]) for it in text.splitlines() if "\t" in it}
                a, b = counts(short_err), counts(long_err)
                operations = long[0] - short[0]
                calls[label] = {call: (b.get(call, 0) - a.get(call, 0)) / operations for call in set(a) | set(b)}
            print("| call | ours | Tokio |\n| --- | --- | --- |")
            for call in sorted(set(calls["ours"]) | set(calls["Tokio"]), key=lambda it: -max(calls["ours"].get(it, 0), calls["Tokio"].get(it, 0))):
                ours, tokio = calls["ours"].get(call, 0), calls["Tokio"].get(call, 0)
                if max(abs(ours), abs(tokio)) >= 0.01:
                    print(f"| {call} | {ours:.2f} | {tokio:.2f} |")


if __name__ == "__main__":
    main()
