"""Bounded recovery of missing frozen history, never a revised-price override."""
from __future__ import annotations
from datetime import date
import json
import time

from . import data, history_sources

MAX_REQUESTS=2
MIN_REMAINING_SECONDS=45


def prefix_status(bars,state):
    """Distinguish a missing boundary from an actual hash disagreement."""
    if bars.empty:return "EMPTY_HISTORY"
    anchor=date.fromisoformat(state["data_start"])
    through=date.fromisoformat(state["data_through"])
    if anchor>through:raise ValueError("invalid frozen prefix interval")
    if anchor<bars.index[0].date() or through>bars.index[-1].date():
        return "MISSING_FROZEN_BOUNDARY"
    prefix=bars.loc[state["data_start"]:state["data_through"]]
    return "EXACT" if not prefix.empty and data.fingerprint(prefix)==state["data_sha256"] else "FROZEN_HASH_MISMATCH"


class PrefixRecovery:
    def __init__(self):
        self.cache={}
        self.requests=0
        self.reported=set()

    def frame(self,asset,market,bars,state,now,deadline):
        status=prefix_status(bars,state)
        if status=="EXACT":return bars
        key=(asset,state["source"],state["data_start"],str(bars.index[-1].date()) if not bars.empty else "")
        def log(result):
            identity=(key,state["data_through"],state["data_sha256"],result)
            if identity not in self.reported:
                self.reported.add(identity)
                print("FORWARD_PREFIX_RECOVERY "+json.dumps({"asset":asset,"source":state["source"],
                    "anchor":state["data_start"],"frozen_through":state["data_through"],
                    "classification":result,"research_only":True},sort_keys=True),flush=True)
        if market.source!=state["source"] or market.cost_bps!=state["cost_bps"]:
            log("SOURCE_OR_COST_MISMATCH");return bars
        # A complete but changed prefix is a provider revision or interior
        # gap, not permission to select whichever version produces a match.
        if status!="MISSING_FROZEN_BOUNDARY" or market.source!="yahoo" or not market.calendar or bars.empty:
            log(status);return bars
        if key not in self.cache:
            if self.requests>=MAX_REQUESTS or deadline-time.monotonic()<MIN_REMAINING_SECONDS:
                log("BOUNDED_RETRY_DEFERRED");return bars
            self.requests+=1
            try:
                symbol=asset.split(":",1)[1]
                fresh=history_sources.equities_long(symbol,market,now,start=state["data_start"],minimum=1)
                # Same adjustment convention, same last completed session,
                # identical overlap with the original independently loaded frame.
                overlap=bars.loc[ state["data_start"]: ]
                if (fresh.empty or fresh.index[-1]!=bars.index[-1] or overlap.empty
                        or not overlap.index.isin(fresh.index).all()
                        or data.fingerprint(fresh.loc[overlap.index])!=data.fingerprint(overlap)):
                    raise ValueError("anchored request disagrees with current source overlap")
                self.cache[key]=fresh
            except Exception:
                self.cache[key]=None
        fresh=self.cache[key]
        if fresh is None:
            log("ANCHORED_REQUEST_UNAVAILABLE_OR_DISAGREES");return bars
        if prefix_status(fresh,state)!="EXACT":
            log("ANCHORED_FROZEN_HASH_MISMATCH");return bars
        log("EXACT_FROZEN_PREFIX_RESTORED")
        return fresh
