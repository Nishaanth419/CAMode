from __future__ import annotations

import asyncio

import httpx
import pytest

from app import model_gate
from scripts import eval_budget


def _response(usage):
    body = {"choices": [{"message": {"content": "x"}}], **({"usage": usage} if usage is not None else {})}
    return httpx.Response(200, json=body, request=httpx.Request("POST", "https://model.invalid"))


def test_the_token_budget_counts_usage_charges_missing_usage_and_refuses_once_spent():
    async def calls(budget_limit):
        with eval_budget.enforced(budget_limit) as budget:
            for usage in ({"prompt_tokens": 600, "completion_tokens": 100}, None, {"total_tokens": 50}):
                await model_gate.call("openai", lambda u=usage: asyncio.sleep(0, _response(u)))
            with pytest.raises(eval_budget.TokenBudgetExceeded):
                await model_gate.call("openai", lambda: asyncio.sleep(0, _response({"total_tokens": 1})))
        return budget

    original = model_gate.call
    budget = asyncio.run(calls(700 + eval_budget.MISSING_USAGE_CHARGE + 50))
    assert model_gate.call is original  # Restored after the run.
    assert (budget.spent, budget.calls, budget.missing_usage, budget.refused) == (700 + eval_budget.MISSING_USAGE_CHARGE + 50, 3, 1, 1)
    assert budget.exceeded and budget.summary()["exceeded"]
    assert "without usage" in budget.report() and "refused over budget" in budget.report()


def test_no_budget_never_refuses():
    async def calls():
        with eval_budget.enforced(None) as budget:
            for _ in range(3):
                await model_gate.call("openai", lambda: asyncio.sleep(0, _response({"prompt_tokens": 10 ** 6, "completion_tokens": 0})))
        return budget

    budget = asyncio.run(calls())
    assert budget.spent == 3 * 10 ** 6 and not budget.exceeded
