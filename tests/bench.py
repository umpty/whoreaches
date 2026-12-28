"""Measures the budgets of docs/brief.md. Run with `make bench` on a quiet machine."""

import json
import statistics
import subprocess
import time

from tests.program import SCRIPT

from whoreaches import marks


def start() -> float:
    runs = []
    for _ in range(15):
        began = time.perf_counter()
        subprocess.run([SCRIPT, "--version"], check=True, capture_output=True)
        runs.append(time.perf_counter() - began)
    return statistics.median(runs)


def judge() -> tuple[float, int]:
    found = marks.Finder([marks.make(f"user{n}", "order") for n in range(50)])
    rows = [
        {"id": n, "name": "x" * 20, "note": "y" * 40, "phone": "+31 6 1234 5678"}
        for n in range(9000)
    ]
    body = json.dumps({"orders": rows}).encode()
    runs = []
    for _ in range(5):
        began = time.perf_counter()
        found.scan([], body)
        runs.append(time.perf_counter() - began)
    return statistics.median(runs), len(body)


def main() -> None:
    print(f"start: median {start() * 1000:.0f} ms of 15 runs, target under 200 ms")
    seconds, size = judge()
    print(f"judge: {size / 1024:.0f} KiB with 50 markers, median {seconds * 1000:.0f} ms of 5 runs")


if __name__ == "__main__":
    main()
