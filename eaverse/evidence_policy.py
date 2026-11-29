"""Market-aware evidence thresholds; gates are about evidence, not profitability."""
from __future__ import annotations

def minimum_forward_entries(frame):
    # Weekly observations contain fewer independent opportunities than daily data.
    return 6 if frame == "1w" else 12

def recovery_limit_days(asset, frame):
    if frame == "1w":
        return 365
    return 120 if asset.startswith("CRYPTO:") else 180

def grade(entries, target):
    if entries is None:return "missing"
    if entries < target:return "insufficient"
    if entries < target * 2:return "minimum"
    return "stronger"
