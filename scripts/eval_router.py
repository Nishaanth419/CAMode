"""Score request routing on evals/request_routing.jsonl.

Keyword rules are always scored (offline, free). With ``--provider`` the AI
classifier is scored too, which calls the real provider once per case:

    set -a; source .env; set +a
    python -m scripts.eval_router --provider openai --min-accuracy 0.9

Exit status is 1 when the classifier scores below ``--min-accuracy``, and 2 when ``--max-tokens-total`` runs out.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from app import agent, router
from scripts import eval_budget

DATASET = Path(__file__).resolve().parent.parent / "evals" / "request_routing.jsonl"


def load_cases() -> list[dict[str, Any]]:
    return [json.loads(line) for line in DATASET.read_text().splitlines() if line.strip()]


def report(name: str, cases: list[dict[str, Any]], predictions: list[str]) -> float:
    correct = sum(case["expected"] == predicted for case, predicted in zip(cases, predictions))
    accuracy = correct / len(cases)
    print(f"\n{name}: {correct}/{len(cases)} correct ({accuracy:.1%})")
    per_label = Counter(case["expected"] for case in cases)
    hits = Counter(case["expected"] for case, predicted in zip(cases, predictions) if case["expected"] == predicted)
    for label in router.CATEGORIES:
        print(f"  {label:16} {hits[label]}/{per_label[label]}")
    for case, predicted in zip(cases, predictions):
        if case["expected"] != predicted:
            print(f"  miss: {case['message'][:60]!r} expected {case['expected']}, got {predicted}")
    return accuracy


async def classify_one(case: dict[str, Any], config: dict[str, str], provider: str) -> tuple[str, float]:
    """Classify one case, retrying rate limits (this script sends requests faster than people do)."""
    for backoff_seconds in (5, 10, 20, 40, None):
        started = time.perf_counter()
        try:
            category = await router.classify(case["message"], case["history"], config, provider=provider)
            return category, (time.perf_counter() - started) * 1000
        except router.RouterError as exc:
            if "HTTP 429" not in str(exc) or backoff_seconds is None:
                return f"error: {exc}", (time.perf_counter() - started) * 1000
            await asyncio.sleep(backoff_seconds)
    raise AssertionError("unreachable")


async def classify_all(cases: list[dict[str, Any]], provider: str, delay_seconds: float,
                       budget: eval_budget.TokenBudget | None = None) -> list[str]:
    config = agent.provider_config(provider)
    predictions, latencies = [], []
    for case in cases:
        if budget is not None and budget.exceeded:
            print(f"\nStopped: the token budget is spent ({budget.report()}).")
            break
        try:
            category, latency_ms = await classify_one(case, config, provider)
        except eval_budget.TokenBudgetExceeded:
            break
        predictions.append(category)
        latencies.append(latency_ms)
        await asyncio.sleep(delay_seconds)
    latencies = sorted(latencies) or [0.0]
    print(f"\nlatency p50 {statistics.median(latencies):.0f} ms, p95 {latencies[int(0.95 * (len(latencies) - 1))]:.0f} ms")
    return predictions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", choices=sorted(agent.PROVIDERS), help="also score the AI classifier")
    parser.add_argument("--min-accuracy", type=float, default=0.9)
    parser.add_argument("--delay", type=float, default=2.0, help="seconds between classifier calls")
    parser.add_argument("--out", help="write the classifier's result to this JSON file")
    eval_budget.add_argument(parser)
    args = parser.parse_args()

    cases = load_cases()
    report("Keyword rules", cases, [agent._keyword_category(case["message"], case["history"]) for case in cases])
    if not args.provider:
        return 0
    config = agent.provider_config(args.provider)
    with eval_budget.enforced(args.max_tokens_total) as budget:
        predictions = asyncio.run(classify_all(cases, args.provider, args.delay, budget))
    scored = cases[:len(predictions)]
    accuracy = report(f"AI classifier ({args.provider}, {config['router_model']}, {router.ROUTER_PROMPT_VERSION})",
                      scored, predictions) if scored else 0.0
    print(budget.report())
    if args.out:
        Path(args.out).write_text(json.dumps({
            "provider": args.provider, "model": config["router_model"], "promptVersion": router.ROUTER_PROMPT_VERSION,
            "accuracy": accuracy, "minAccuracy": args.min_accuracy, "budget": budget.summary(),
            "cases": [{"message": c["message"], "expected": c["expected"], "predicted": p} for c, p in zip(scored, predictions, strict=True)],
        }, ensure_ascii=False, indent=1))
    if budget.exceeded:
        return eval_budget.EXIT_OVER_BUDGET
    return 0 if accuracy >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
