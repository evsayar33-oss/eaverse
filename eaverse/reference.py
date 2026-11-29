"""Independent next-open execution checks for unit and fractional allocations."""
import numpy as np
from backtesting import Backtest, Strategy


def replay_positions(ohlc, orders, fee):
    """orders[i] is the signed unit position requested at close i for open i+1."""
    class Replay(Strategy):
        def init(self):
            pass

        def next(self):
            target = orders[len(self.data) - 1]
            if self.position.size == target:
                return
            self.position.close()
            if target > 0:
                self.buy(size=1)
            elif target < 0:
                self.sell(size=1)

    stats = Backtest(ohlc, Replay, cash=max(1e6, 10 * ohlc.High.max()),
                     commission=fee, trade_on_close=False).run()
    return stats["_trades"]


def fractional_audit(bars, desired, fee, report):
    """Independent cash/units ledger under the frozen proportional-fee convention.

    Orders are delayed two sessions. Rebalance at the open, deduct commission
    from pre-order equity, allocate post-fee equity, then mark the next open.
    Liquidate at each fold boundary. No vectorized research arithmetic is called.
    """
    checked = round_trips = 0
    opens = bars.open.to_numpy(dtype=float)
    weights = desired.to_numpy(dtype=float)
    if not np.isfinite(opens).all() or (opens <= 0).any():
        return {"status": "mismatch", "reason": "invalid_open_price"}
    for fold in report["folds"]:
        start, end = bars.index.get_indexer([fold["start"], fold["end"]])
        if not 0 <= start < end:
            return {"status": "mismatch", "reason": "fold_dates"}
        cash, units, peak, drawdown, previous = 1., 0., 1., 0., 0.
        trades = 0
        for i in range(start, end):
            price = float(opens[i])
            equity = cash + units * price
            if not np.isfinite(equity) or equity <= 0:
                return {"status": "mismatch", "reason": "invalid_equity"}
            target = float(weights[i-2]) if i >= 2 else 0.
            # Fees apply to the requested allocation minus the actual marked
            # holding. The model allocates the remaining equity at this open.
            commission = fee * abs(target * equity - units * price)
            remaining = equity - commission
            units = target * remaining / price
            cash = remaining - units * price
            if previous > 0 and target == 0:
                trades += 1
            previous = target
            marked = cash + units * float(opens[i+1])
            if i == end-1:
                marked -= fee * units * float(opens[i+1])
            peak = max(peak, marked)
            drawdown = max(drawdown, 1 - marked / peak)
        if not np.isclose(marked-1, fold["net"], atol=1e-9, rtol=1e-9):
            return {"status": "mismatch", "reason": "net_return"}
        if not np.isclose(drawdown, fold["drawdown"], atol=1e-9, rtol=1e-9):
            return {"status": "mismatch", "reason": "drawdown"}
        if trades != fold["trades"]:
            return {"status": "mismatch", "reason": "trade_count"}
        checked += trades
        round_trips += trades + int(previous > 0)
    return {"status": "matched" if round_trips else "no_trades",
            "round_trips": round_trips, "completed_trades": checked,
            "engine": "independent_cash_units_ledger", "sizing": "fractional"}


def audit_validation(bars, desired, cost_bps, report):
    """Compare the full-allocation model, fold by fold, including forced final exits."""
    if (not desired.index.equals(bars.index) or not np.isfinite(desired.to_numpy()).all()
            or (desired < 0).any() or (desired > 1).any()
            or not np.isfinite(cost_bps) or not 0 <= 2*cost_bps < 10000):
        return {"status": "mismatch", "reason": "invalid_exposure_or_cost"}
    fee = 2 * cost_bps / 10000
    if not desired.isin([0., 1.]).all():
        return fractional_audit(bars, desired, fee, report)
    checked = 0
    for fold in report["folds"]:
        start, end = bars.index.get_indexer([fold["start"], fold["end"]])
        frame = bars.iloc[start-2:end+1].rename(columns=str.title)
        weights = desired.shift(2).iloc[start:end].to_numpy()
        orders = np.r_[0, weights, 0, 0]
        fills = replay_positions(frame, orders, fee)
        changes = np.diff(np.r_[0, weights, 0])
        entries = np.flatnonzero(changes == 1) + 2
        exits = np.flatnonzero(changes == -1) + 2
        if not (np.array_equal(fills.EntryBar, entries) and np.array_equal(fills.ExitBar, exits)):
            return {"status": "mismatch", "reason": "fill_dates"}
        net = 1.
        for trade in fills.itertuples():
            if trade.Size != 1 or trade.EntryPrice != frame.Open.iloc[trade.EntryBar] or trade.ExitPrice != frame.Open.iloc[trade.ExitBar]:
                return {"status": "mismatch", "reason": "fill_size_or_price"}
            # Native fractional-equity convention: costs multiply equity on both sides.
            net *= (trade.ExitPrice / trade.EntryPrice) * (1 - fee) ** 2
        if not np.isclose(net - 1, fold["net"], atol=1e-9, rtol=1e-9):
            return {"status": "mismatch", "reason": "net_return"}
        checked += len(fills)
    return {"status": "matched" if checked else "no_trades", "round_trips": checked,
            "engine": "backtesting.py", "unit_size": 1}
