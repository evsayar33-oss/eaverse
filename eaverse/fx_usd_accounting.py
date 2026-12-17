"""Explicit USD research accounting for FX/metals; not a broker execution model."""
import math
def usd_round_trip(*,side,units,entry_bid,entry_ask,exit_bid,exit_ask,quote_currency,
                   quote_to_usd_bid=None,quote_to_usd_ask=None,commission_usd,financing_usd):
    if side not in ("long","short") or not quote_currency:raise ValueError("side/currency")
    vals=(units,entry_bid,entry_ask,exit_bid,exit_ask,commission_usd,financing_usd)
    if not all(type(v) in (int,float) and math.isfinite(v) for v in vals) or units<=0 or not 0<entry_bid<=entry_ask or not 0<exit_bid<=exit_ask or commission_usd<0:
        raise ValueError("invalid fill/cost")
    q=units*(exit_bid-entry_ask if side=="long" else entry_bid-exit_ask)
    if quote_currency=="USD":rate=1.0
    else:
        if not all(type(v) in (int,float) and math.isfinite(v) for v in (quote_to_usd_bid,quote_to_usd_ask)) or not 0<quote_to_usd_bid<=quote_to_usd_ask:
            raise ValueError("exact conversion quote required")
        rate=quote_to_usd_bid if q>=0 else quote_to_usd_ask
    return q*rate-commission_usd+financing_usd
