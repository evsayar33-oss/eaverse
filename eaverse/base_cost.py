"""Separate order-free baseline observations; never alter frozen executors."""

import pandas as pd

from .research import PAPER_EXECUTION_DELAY, history_metrics as _stress_history, simulation, stats


def baseline_history_review(bars, desired, index, cost_bps, periods):
    """Observe the 1× case on identical dates without changing the existing gate."""
    # The frozen helper doubles its input. Supply half to evaluate 1× on
    # the exact same returns/gates without touching or rehashing its code.
    estimate = _stress_history(bars, desired, index, cost_bps / 2, periods)
    return {
        "net": estimate["net"], "benchmark_net": estimate["benchmark_net"],
        "drawdown": estimate["drawdown"], "trades": estimate["trades"],
        "profitable_folds": estimate["profitable_folds"], "risk_reason": estimate["risk_reason"],
        "pass": bool(estimate["pass"] and estimate["net"] > estimate["benchmark_net"]),
    }


def baseline_paper_review(bars, desired, start, stop, cost_bps):
    """Read-only 1× measurement; it cannot change the frozen PAPER verdict."""
    returns, trades, _ = simulation(bars, desired, start, stop, cost_bps, delay=PAPER_EXECUTION_DELAY)
    benchmark, _, _ = simulation(bars, pd.Series(1.0, index=bars.index), start, stop, cost_bps)
    return {
        "policy": "BASE_COST_RESEARCH_V1", "baseline_one_way_bps": cost_bps,
        "stress_one_way_bps": 2 * cost_bps,
        "baseline_1x": {**stats(returns, trades), "benchmark_net": stats(benchmark, 0)["net"]},
        "modelled_cost_not_observed_fills": True, "trade_authorized": False,
    }


def independent_audit(bars, desired, index, cost_bps, periods):
    """Check baseline fills and dates through the unchanged independent executor."""
    from .reference import audit_validation

    one_way = cost_bps / 2
    metrics = _stress_history(bars, desired, index, one_way, periods)
    return audit_validation(bars, desired, one_way, metrics)["status"]
