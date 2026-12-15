"""Summarise a load test's answer log (``LOAD_LOG``) per user step: answers, failures by kind, answer times.

    python loadtest/summarise.py results/answers.jsonl --settle 30

Answers that started within ``--settle`` seconds of a step's start are left out, so each row shows the step's
steady state rather than the ramp from the step before.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log")
    parser.add_argument("--settle", type=float, default=30.0)
    args = parser.parse_args()
    with open(args.log, encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    step_start: dict[int, float] = {}
    for row in rows:  # A row is written when its answer ends; it started `seconds` before.
        row["start"] = row["t"] - row["seconds"]
        step_start[row["users"]] = min(step_start.get(row["users"], row["start"]), row["start"])
    groups: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        if row["start"] >= step_start[row["users"]] + args.settle:
            groups[row["users"]].append(row)
    print(f"{'users':>5}  {'answers':>7}  {'ok':>4}  {'per min':>7}  {'p50 s':>6}  {'p95 s':>6}  failures")
    for users in sorted(groups):
        group = groups[users]
        ok = [row["seconds"] for row in group if row["outcome"] == "answer"]
        span = max(row["t"] for row in group) - min(row["start"] for row in group)
        failures = Counter(row["outcome"] for row in group if row["outcome"] != "answer")
        p50 = statistics.median(ok) if ok else float("nan")
        p95 = statistics.quantiles(ok, n=20)[-1] if len(ok) >= 2 else (ok[0] if ok else float("nan"))
        rate = len(ok) / span * 60 if span > 0 else float("nan")
        print(f"{users:>5}  {len(group):>7}  {len(ok):>4}  {rate:>7.1f}  {p50:>6.1f}  {p95:>6.1f}  "
              + (", ".join(f"{kind} {count}" for kind, count in failures.most_common()) or "none"))


if __name__ == "__main__":
    main()
