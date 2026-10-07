"""Developer-side token accounting for every AI Sandbox call.

Each call appends one line to usage_log.jsonl (git-ignored) and prints a short
summary in the server terminal. Run `python server.py --usage` for monthly totals.

The AI Sandbox caps spending at $250 a month and gives no real-time report, so
this log is the developer's running count. Costs are estimates: edit
PRICES_PER_MILLION to match Portkey's model cost table for the models you use.
"""
import json
import os
import threading
from collections import defaultdict
from datetime import datetime, timezone

LOG_PATH = os.environ.get("USAGE_LOG_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "usage_log.jsonl"))
MONTHLY_LIMIT_USD = 250.0

# USD per 1 million tokens: (prompt, completion). Unlisted models show tokens
# but no cost estimate. Check Portkey's cost table before relying on these.
PRICES_PER_MILLION = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
}

_lock = threading.Lock()


def estimate_cost(model, prompt_tokens, completion_tokens):
    prices = PRICES_PER_MILLION.get(model)
    if not prices:
        return None
    return (prompt_tokens * prices[0] + completion_tokens * prices[1]) / 1_000_000


def record(model, purpose, usage):
    """Log one call's token usage. Never raises: accounting must not break the app."""
    usage = usage if isinstance(usage, dict) else {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    entry = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model,
        "purpose": purpose,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": int(usage.get("total_tokens") or prompt + completion),
    }
    cost = estimate_cost(model, prompt, completion)
    try:
        with _lock, open(LOG_PATH, "a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
    except OSError:
        pass
    month = summarize()
    cost_text = f" ~${cost:.4f}" if cost is not None else ""
    month_cost = f", ~${month['estimated_cost_usd']:.2f} of ${MONTHLY_LIMIT_USD:.0f}" if month["estimated_cost_usd"] else ""
    print(f"[usage] {purpose} {model}: {prompt} in + {completion} out = {entry['total_tokens']} tokens{cost_text} "
          f"| this month: {month['total_tokens']} tokens in {month['calls']} calls{month_cost}", flush=True)
    return entry


def read_entries():
    try:
        with open(LOG_PATH, encoding="utf-8") as log:
            for line in log:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def summarize(month=None):
    """Totals for one calendar month (UTC), overall and per model and purpose."""
    month = month or datetime.now(timezone.utc).strftime("%Y-%m")
    totals = {"month": month, "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
              "estimated_cost_usd": 0.0, "unpriced_models": [], "by_model": {}, "by_purpose": {}}
    by_model = defaultdict(lambda: {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
    by_purpose = defaultdict(lambda: {"calls": 0, "total_tokens": 0})
    unpriced = set()
    for entry in read_entries():
        if not str(entry.get("time", "")).startswith(month):
            continue
        model = entry.get("model", "?")
        for bucket in (totals, by_model[model]):
            bucket["calls"] += 1
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                bucket[key] += int(entry.get(key) or 0)
        purpose = by_purpose[entry.get("purpose", "?")]
        purpose["calls"] += 1
        purpose["total_tokens"] += int(entry.get("total_tokens") or 0)
        cost = estimate_cost(model, int(entry.get("prompt_tokens") or 0), int(entry.get("completion_tokens") or 0))
        if cost is None:
            unpriced.add(model)
        else:
            totals["estimated_cost_usd"] += cost
    totals["by_model"] = dict(by_model)
    totals["by_purpose"] = dict(by_purpose)
    totals["unpriced_models"] = sorted(unpriced)
    totals["estimated_cost_usd"] = round(totals["estimated_cost_usd"], 4)
    return totals


def print_report(month=None):
    data = summarize(month)
    print(f"AI Sandbox usage for {data['month']} (log: {LOG_PATH})")
    print(f"  {data['calls']} calls, {data['prompt_tokens']} prompt + {data['completion_tokens']} completion "
          f"= {data['total_tokens']} tokens")
    print(f"  Estimated cost: ${data['estimated_cost_usd']:.2f} of the ${MONTHLY_LIMIT_USD:.0f} monthly limit")
    if data["unpriced_models"]:
        print(f"  No price set for: {', '.join(data['unpriced_models'])} (add them to PRICES_PER_MILLION in usage.py)")
    for model, row in sorted(data["by_model"].items()):
        print(f"  {model}: {row['calls']} calls, {row['total_tokens']} tokens")
    for purpose, row in sorted(data["by_purpose"].items()):
        print(f"  {purpose}: {row['calls']} calls, {row['total_tokens']} tokens")
