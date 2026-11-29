# Role-aware indicator research (v1)

The existing generic combinations and archived experiments remain immutable. A new
version of the research ledger tests **structured trading hypotheses** across
every successfully fetched asset in the regular CRYPTO, US and BIST universe
rotation, not just the one asset selected by generic combination focus.

## Executable hypotheses

* Start with EMA(9,21,50,100). Long setup requires strictly ordered fast to
  slow averages; short uses strictly reversed ordering. Mixed/neutral trends
  are not implicitly shorts. Test the full stack transition, fast cross,
  pullback/reclaim, prior-channel breakout and persistent trend state separately.
* Confirmation is a separate role (relative volume vs prior baseline; named
  directional and non-directional indicators). A trigger can remain eligible
  for an explicitly frozen number of completed bars while trend stays aligned;
  confirmation can also precede a trigger in parameter variants. Volume fading
  does not liquidate positions. Exit rules independently test stack break,
  fast/slow cross, price crossing fast EMA and opposite stack. Stop, take profit,
  trailing, partial exit, staged entry, hold limits and exposure are also varied.
* Every bank and legacy family is registered as a confirmation. Both sides
  have explicit rules; activity/strength measures such as ADX and volume can
  confirm either side. Momentum recovery tests include directional threshold
  crosses. Curated combinations deliberately cover Supertrend/RSI,
  WaveTrend/StochRSI, Ichimoku/CMF/ADX, Bollinger/CCI/RSI, all seven requested
  indicators together, and OBV/MACD/MFI.
* An independent non-EMA lane rotates directional trend-family states with
  distinct indicator triggers (including oscillator recovery and crossover),
  optional extra family confirmation and volume. Supertrend/WaveTrend,
  Ichimoku/RSI, Supertrend/StochRSI, MACD/CCI and other explicit role pairs
  begin the search. Trend break, opposite trend and trigger reversal are
  independent exits; these hypotheses need no EMA stack.
* A dedicated protective-control lane tests a finite set of preregistered
  ATR-stop, take-profit, trailing, max-hold, fractional exposure, staged
  entry and alternative-exit overlays on priority EMA and non-EMA hypotheses.
  These are independent tests, not a looser recovery gate or selective
  re-testing of prior validation winners.
* Like Tier-1's timeframe confluence approach, compare strict HTF confirmation
  against a weighted grade. The daily entry uses the previous completed week;
  the weekly entry uses the previous completed month; no partial higher
  timeframe close is visible to a lower bar. Equal economic-group voting is
  compared with all/any/majority, avoiding automatic overweight of duplicated
  momentum signals. No Tier-1 live adaptive weights are backfilled.
* The initial foundation lane gives priority to the exact four EMA periods,
  volume-confirmed alignment, an unfiltered control and fast cross; then
  pullback, persistent-state controls, graded/strict HTF context and breakouts. All three directions are
  independent specs. Alternative registered ordered EMA stacks cover every
  four-period subset of the declared period grid and several explicit presets.
  All singleton, pair and higher-order family subsets have deterministic ranks.
  Direction, voting and trigger variants rotate across large subsets so AND-only
  variants cannot dominate their astronomical prefix. Separate seeded parameter
  generation varies rules, timing, risk and settings.

The base catalog is finite but extremely large; it is not a claim that all
possible real-valued parameter choices or all hypotheses are already tested.
Cursor ranks, missing history/undefined inputs and tested identities survive
restarts and archiving. A completed attempt is never rerun merely because it
lost. Unavailable history is not counted as a test. The new lane uses existing
free daily sources; 1h/4h and other intraday history are not fabricated.

## Evidence

Next-open, stop-first OHLC simulation retains fees, short borrow assumptions,
full-path survival/recovery measurements and separate chronological 75/25
historical discovery/validation returns (weekly-compounded evidence with
checksum). Actual Superlab research receipts are generated through the existing
qualification workflow. Dual-positive histories are considered by the same
conditional PAPER engine, including its additional historical folds,
continuous recovery test and strictly future 90 strategy-bar observation.
No new drawdown percentage limit, real orders, central ACCEPT or automatic LIVE.
The dashboard shows real counts by market/frame and lane separately from
catalog size and missing-history debt; active role strategies expose exact
rules and settings.
