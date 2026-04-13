# Binance XAU Weekend Fair Value Model

## Scope

This note studies the Binance gold market most relevant to the weekend fair-value
question:

- Target contract: `XAUUSDT` on Binance USD-M Futures
- Related proxy market: `PAXGUSDT` on Binance as a 24/7 tokenized-gold proxy

This is the right target because `XAUUSDT` is the unusual **TradFi perpetual**
whose reference markets can become stale on weekends and holidays. `PAXGUSDT`
is useful as a shadow reference, but it is not the same product and should not
be treated as the fair price one-for-one.

## What We Reused From The Oil Model

The prior oil work in `/Users/abhishekpingle/Downloads/claudetradexyzoil`
correctly used this architecture:

- `total spread = baseline basis + event premium`
- derive the event premium from exchange mechanics
- keep structural parameters fixed unless repeated events genuinely identify them
- validate on history instead of aggressively fitting

For gold, that architecture carries over. The **event itself does not**.

Oil's event premium came from a **known scheduled oracle-roll path**. Gold's
event premium comes from a **stale-reference window** where the Binance index is
fixed while traders continue to price the perp against a live weekend gold
proxy.

## Exact Market We Studied

### Primary market

`XAUUSDT` is the correct market to analyze.

Reasons:

- it is the gold contract used in the repo's Binance funding and weekend-yield work
- Binance treats it as a **TradFi perp**, not a normal crypto perp
- its underlying reference process can enter a stale/fixed mode during weekends,
  holidays, and other inactive periods
- its funding interval and caps are product-specific

### Not the primary target

`PAXGUSDT` is not the main object of study.

It is still useful because:

- it trades 24/7
- it behaves much more like a live weekend gold proxy
- in the repo's local history it tracks weekend funding dynamics much better
  than Binance's own `XAUUSDT` fixed index feed

In the upgraded model we do **not** use raw `PAXG` alone. We use a simple
cross-venue shadow basket:

- Binance `PAXGUSDT`
- Bybit `XAUTUSDT`
- Bybit `PAXGUSDT`

Each proxy is first mapped into Binance `XAU` space using active-hours data, and
the model then takes the equal-weight average of those mapped levels.

## Binance Mechanics

The official Binance support pages were JavaScript-gated in this environment, so
the formulas below are taken from official Binance doc/announcement URLs
surfaced via search and cross-checked against the repo's observed behavior.

Relevant official pages:

- [Introduction to Binance Futures Funding Rates](https://www.binance.com/en/support/faq/detail/360033525031)
- [What Are Mark Price and Price Index in USDⓈ-Margined Futures?](https://www.binance.com/en/support/faq/detail/360033525071)
- [Perpetual Futures on Traditional Assets](https://www.binance.com/en/support/faq/detail/fe7dcdf24f1943d98b368f5f9f744398)
- [Important Updates on the Funding Rate of XAUUSDT... (2026-01-30)](https://www.binance.com/en/support/announcement/detail/55bd3594394a46daa910df5746355ff4)
- [Index Constituents endpoint](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Index-Constituents)

### Funding

Binance's post-2025 funding-rule form for USD-M perps can be summarized as:

```text
Funding Rate F = [P + clamp(I - P, -0.05%, +0.05%)] / (8 / N)
```

Where:

- `P` = average premium index over the funding interval
- `I` = interest/base-rate term
- `N` = funding interval in hours

For `XAUUSDT` specifically:

- funding interval = `4h`
- interest term = `0`
- cap/floor = `±0.50%` per interval
- Binance explicitly exempted `XAUUSDT` from the normal auto-shortening rule
  that can push some symbols to `1h` intervals

Interpretation:

- actual funding paid is the **per-interval** `funding_rate`
- annualized funding (`funding_apr`) is just a convenience transform:

```text
funding_apr = funding_rate × (24 / 4) × 365 × 100
```

- because `I = 0`, small premiums often land inside a dead zone and produce
  zero or near-zero funding

### Actual funding paid

Funding cashflow is:

```text
funding_payment = position_notional × funding_rate
```

This is the economically relevant quantity. The quoted APR can look huge during
weekends because it annualizes a single 4-hour print.

### Mark price

During normal active hours, Binance's standard mark formula is:

```text
Mark Price = median(Price1, Price2, Contract Price)
Price1 = Index Price × (1 + Last Funding Rate × time_to_next_funding / funding_period)
Price2 = Index Price + 30s moving-average basis
```

### Index price

During active hours the price index is a weighted live reference basket.

As of the Jan 29, 2026 constituent update surfaced in Binance's announcement:

- `PAXGUSDT` on Binance: `1%`
- `XAU/USD:AFX` from Dxfeed: `33%`
- `C.XAU/USD` from Massive: `33%`
- `XAU` from Pyth: `33%`

### TradFi-perp inactive mode

This is the crucial gold-specific mechanic.

Per Binance's TradFi-perp FAQ/search summary:

- during weekends / holidays / inactive periods the **Price Index enters Fixed
  Mode**
- the **Mark Price enters EWMA-Smoothed Mode**
- the transition between modes is blended to avoid jumps
- for commodity TradFi perps like `XAUUSDT`, the mark is constrained to stay
  within `±3%` of the index

That means the weekend price is not just "index + premium" in the usual crypto
perp sense. It is a product with a stale reference and an indicative mark that
is still allowed to move.

## What The True Event Is

The event analogous to the oil oracle-roll premium is:

> **A stale-reference regime in which Binance's `XAUUSDT` index is fixed while
> the perp continues trading and funding continues settling.**

The recurring weekend is simply the most important and easiest-to-observe
version of that event.

### What closes and what stays open

- the `XAUUSDT` perp itself continues trading
- funding continues every `4h`
- the underlying gold reference basket is degraded / inactive
- Binance's `XAUUSDT` **index** can stop reflecting live gold and enter Fixed
  Mode
- the `XAUUSDT` **mark** still moves

### Practical UTC schedule

The repo's clean-yield convention uses:

- stale weekend window: `Fri 22:00 UTC -> Sun 22:00 UTC`

That should be treated as the operational approximation, not a metaphysical law.
The better event definition is:

- **event starts** when the Binance `XAUUSDT` index stops updating and becomes stale
- **event ends** when live index updates resume

This matters because holidays and maintenance windows are smaller versions of
the same event.

## Does A Structural Fair-Value Model Exist?

Yes, but only **conditional on a live shadow gold reference**.

Without a live weekend proxy there is no unique point fair price. There is only
an event band.

With a shadow reference `Q_t`, a structural model exists.

In the current implementation:

```text
Q_t = average(
    mapped Binance PAXG,
    mapped Bybit XAUT,
    mapped Bybit PAXG
)
```

## Decomposition

Define:

- `I0` = stale Binance `XAUUSDT` index during the event
- `Q_t` = shadow live gold reference during the event
- `B_t` = baseline active-hours basis between `XAUUSDT` mark and the proxy
- `W_t` = weekend premium

Then:

```text
Mark_t - I0 = B_t + W_t
```

And the key point is:

```text
W_t = shadow_gap_t - remaining_funding_drag_t
shadow_gap_t = Q_t - I0
```

So the point fair-value formula is:

```text
fair_mark_t = Q_t + B_t - remaining_funding_drag_t
```

This is the right adaptation of the oil architecture.

## Why It Is Not Just The PAXG Price

If the live weekend gold proxy basket jumps higher on Saturday:

- a long in `XAUUSDT` does get marked up
- but the long still owes funding through the remaining weekend intervals
- a short entered now has not yet collected those future funding payments

So it is **not** fair for `XAUUSDT` to teleport instantly to the full shadow
reference.

The fair price should be:

- **below** the shadow reference on an up-weekend
- **above** the shadow reference on a down-weekend

by roughly the remaining funding drag still owed between now and the next index
reset.

That is the same core intuition as pricing around a known event:

- the full event move is not immediately distributable to one side if the carry
  transfer happens over time

## The Right Time Profile

The gold weekend premium should **not** default to the oil model's exponential
form.

The correct default form is:

- **discrete funding-step recursion** at Binance's `4h` funding timestamps
- with optional linear interpolation between steps

Reason:

- funding is paid on a discrete grid
- the rate itself has a dead zone, clamp, and hard cap
- the inactive-hours mark is EWMA-smoothed, but the economic transfer still
  happens through discrete funding settlements

### Discrete recursion

Let `s_k` be the fair spread as a fraction of the stale index at funding step
`k`, and let `f(s_k)` be the per-interval funding implied by that spread.

Then the fair no-free-lunch condition is:

```text
s_k + f(s_k) = s_{k+1}
```

Interpretation:

- the mark premium can increase from one step to the next
- but a long should not get that increase **plus** avoid paying the funding that
  finances it

Terminal condition near reset:

```text
s_T = ((Q_T + B_T) - I0) / I0
```

That is: once the index is about to unfreeze, there is no remaining funding drag
left to discount.

## Structural Assumptions vs Live State Variables

### Structural assumptions

- funding interval = `4h`
- interest term for `XAUUSDT` = `0`
- clamp band = `±0.05%` in the funding formula
- cap/floor = `±0.50%` per interval
- max mark deviation from stale index = `±3%`
- stale-event schedule approximated as `Fri 22:00 -> Sun 22:00 UTC`
- interpolation between funding anchors = linear

### Live state variables

- current stale index `I0`
- current mark
- current proxy price `Q_t`
- current time to next funding
- time to next reference reset
- current baseline spread estimate from active hours

## Historical Evidence Around Weekends

Using the repo's local archived sample (`Dec 2025 -> Feb 2026`):

- weekend funding cashflow correlated strongly with `PAXG` weekend moves
- weekend funding cashflow correlated strongly with `XAUUSDT` mark and premium changes
- weekend funding cashflow did **not** correlate well with Binance's own fixed
  `XAUUSDT` index during the stale window

Empirical weekend correlations from the local sample:

- funding vs `PAXG` index move: `0.964`
- funding vs `XAUUSDT` mark move: `0.931`
- funding vs `XAUUSDT` premium change: `0.931`
- funding vs `XAUUSDT` index move: `-0.113`

That is exactly what a stale-index event should look like.

## Validation Of The First-Pass Model

Code artifact:

- `scripts/model_binance_weekend_fair_value.py`

Outputs:

- `data/processed/binance_weekend_fair_value/xauusdt_weekend_fair_curve.csv`
- `data/processed/binance_weekend_fair_value/xauusdt_weekend_fair_summary.csv`
- `data/processed/binance_weekend_fair_value/xauusdt_current_fair_snapshot.csv`

Validation on the local weekend sample:

### Earlier single-proxy version

- weekend-level sign accuracy on mean spread: `100%`
- point-level sign accuracy when actual spread exceeds `5 bps`: `78.3%`
- overall MAE: `12.1 bps`
- median absolute error: `8.0 bps`

### Upgraded defensible multi-proxy basket

- weekend-level sign accuracy on mean spread: `100%`
- point-level sign accuracy when actual spread exceeds `5 bps`: `77.4%`
- overall MAE: `9.4 bps`
- median absolute error: `6.1 bps`

That is a meaningful improvement in magnitude error without resorting to an
unstable overfit basket.

Interpretation:

- the model is good enough as a **structural screening / monitoring framework**
- it is **not** yet good enough to justify large leverage on its own
- it overshoots some of the most extreme weekends, which likely reflects:
  - proxy mismatch (even the improved multi-proxy basket is still not the true Binance index basket)
  - simplified premium-to-funding mapping
  - missing exact inactive-hours EWMA details from the exchange

## What We Assume vs What We Observe

### Directly observed

- `XAUUSDT` mark
- `XAUUSDT` stale index
- `XAUUSDT` historical funding
- `PAXGUSDT` proxy index
- active-hours baseline spread estimate

### Assumed

- current proxy is a martingale-style estimate of reopen reference unless the
  user supplies a separate gold view
- premium index can be approximated from fair spread vs stale index
- linear interpolation between funding anchors is acceptable until Binance's
  exact inactive-mode EWMA is documented more precisely

## Is There A Tradeable Edge?

Possibly, but only as a **conditional relative-value signal**, not as a free
lunch.

The best framing is:

- compute fair mark from shadow gold + baseline basis - remaining funding drag
- compare actual mark to fair mark
- only call it an edge if the deviation exceeds:
  - model error
  - fees / slippage
  - proxy error
  - event-timing uncertainty

Right now the framework looks more like:

- **good for monitoring**
- **good for understanding when weekend pricing is rich or cheap**
- **not yet proven as a standalone high-confidence alpha source**

## Recommendation

Use this model in three layers:

1. **Target price**
   `fair_target_reopen_mark = shadow_live_ref + baseline_basis`

2. **Current fair**
   `fair_mark_now = fair_target_reopen_mark - remaining_funding_drag`

3. **Signal**
   `actual_mark - fair_mark_now`

That gives a clean decomposition:

- baseline basis
- shadow weekend gap
- remaining funding drag
- residual edge
