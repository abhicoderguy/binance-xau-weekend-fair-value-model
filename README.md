# Binance Gold Weekend Fair Value

This note explains, in plain English, how to think about Binance's `XAUUSDT`
market over the weekend, why the naive "`XAUUSDT` should just equal `PAXG`"
view is wrong, how funding changes the answer, and how to build a fair-value
model that a trader can actually use.

The target reader is a curious retail or semi-professional trader who is
comfortable with perp funding and basis trades, but does not want to reverse
engineer the whole setup from exchange rules and raw CSV files.

## The trade in one sentence

When Binance's `XAUUSDT` reference basket becomes stale over the weekend, the
perp should trade around a **live weekend gold proxy**, but not at the full
proxy price. It should trade at the live proxy **minus the funding still left
to transfer before the reference wakes up again**.

That one sentence is the whole model.

## Why this market is interesting

At first glance the setup looks simple:

1. Gold reference markets slow down or go stale over the weekend.
2. Binance `XAUUSDT` keeps trading.
3. `PAXG`-like markets keep moving 24/7.
4. So people naturally think the perp should just follow `PAXG`.

That intuition is directionally right, but incomplete.

The missing piece is funding.

## Why the naive model is wrong

Imagine `PAXG` jumps `+1%` on Saturday because traders expect gold to reopen
higher on Monday.

A naive trader says:

> "If gold is up 1%, Binance `XAUUSDT` should instantly trade up 1% too."

But if Binance marked the perp all the way to that level immediately:

- longs would receive the full mark-up right away
- longs could potentially close early and lock it in
- shorts would not have collected the rest of the weekend funding yet

That is not a fair economic transfer.

If the whole move is paid immediately to longs, but the carry transfer to shorts
happens only gradually through the remaining funding windows, the long is
getting too much too soon.

So the fair price should usually be:

- **below** the full `PAXG` move on an up-weekend
- **above** the full `PAXG` move on a down-weekend

The size of that gap is the **remaining funding drag**.

## The key mental model

This behaves a bit like pricing around a known event.

Not because `XAUUSDT` is literally an option, but because the market is trying
to price a future adjustment that has not fully happened yet.

Here is the right sequence:

1. A trader forms a view of where gold should be if the reference basket were
   live right now.
2. The perp starts moving toward that level.
3. But it does not move all the way there, because funding still has to transfer
   value between longs and shorts before the reference catches up.
4. As the weekend passes, the amount of future funding left to pay shrinks.
5. So the fair price can rationally move closer and closer to the reopen target.

That is why the weekend premium should **build over time**, not just appear all
at once.

## What exact market we are studying

The correct target is:

- `Binance XAUUSDT`

Not:

- `PAXGUSDT`

Why?

Because `XAUUSDT` is the unusual product. It is the Binance gold-linked TradFi
perp whose index can enter a stale mode while the perp keeps trading.

`PAXGUSDT` is just a helper market. It is useful because it is 24/7 and behaves
more like a live weekend gold reference, but it is not the contract we are
pricing.

## What Binance is actually doing

The important mechanics are:

- `XAUUSDT` funds every `4h`
- the interest term for this contract is effectively `0`
- funding is capped/floored at `±0.50%` per interval
- in inactive periods, the **index** can go into a fixed mode
- the **mark** can still move in an inactive-hours smoothing mode
- the mark is constrained to remain within `±3%` of the index

So this is not a standard crypto perp where both mark and index are just humming
along 24/7 from live spot venues.

It is a product where the reference can go stale, while the tradable market
keeps updating.

## The true event

The event is not "the weekend" in some vague sense.

The true event is:

> **A stale-reference window in which Binance's `XAUUSDT` index stops tracking
> live gold, while the perp and its funding mechanism keep running.**

The recurring weekend is simply the most obvious version of that event.

That is the exact gold analogue of the oil model's "oracle roll event":

- oil: scheduled oracle weight shifts
- gold: stale reference and later reset / reopen

## The decomposition that matters

The market spread should not be treated as one blob.

The right decomposition is:

```text
total spread = baseline basis + weekend premium
```

Where:

- `baseline basis` is the normal non-event spread between Binance `XAUUSDT` and
  a live gold proxy
- `weekend premium` is the extra spread caused by the stale-reference event

This is the same conceptual move that made the oil model useful.

## A better way to say it

Let:

- `I0` = stale Binance `XAUUSDT` index
- `Q_t` = a live shadow gold reference
- `B_t` = baseline basis
- `W_t` = weekend premium

Then:

```text
mark_t - I0 = B_t + W_t
```

And the useful insight is:

```text
W_t = shadow_gap_t - remaining_funding_drag_t
shadow_gap_t = Q_t - I0
```

So the fair-value formula is:

```text
fair_mark_t = Q_t + B_t - remaining_funding_drag_t
```

That is the model in one line.

## Why this is not just "copy PAXG"

There are two reasons.

### 1. Static level mismatch

Even during active hours, `PAXG` is not identical to Binance's live `XAU` basket.
It is one gold-linked instrument among several possible references.

So we do not want to use raw `PAXG` levels blindly.

### 2. Dynamic timing mismatch

More importantly, even if `PAXG` perfectly represented live weekend gold, the
perp should still not immediately equal it because funding is still left to pay.

That is the deeper economic point.

## A toy example

Suppose:

- stale Binance index = `5000`
- shadow live weekend gold = `5050`
- normal basis = `-5`
- remaining funding drag = `20`

Then:

```text
fair_target_reopen = 5050 - 5 = 5045
fair_now           = 5045 - 20 = 5025
```

So even though the live shadow gold price says "we should reopen around 5045,"
the fair price **right now** is only `5025` because the longs still owe funding
between now and the reset.

If you removed that drag and marked the perp instantly to `5045`, longs would be
getting paid too much too early.

## How the time profile should work

This is where the oil analogy helps, but also where we have to be careful.

For oil, the event premium came from a known roll schedule, and the model used a
piecewise exponential shape.

For gold, the default shape should **not** be copied from oil. The funding
mechanics are different.

Binance funding happens on a `4h` grid. So the cleanest structural model is a
**discrete funding-step recursion**:

```text
s_k + f(s_k) = s_{k+1}
```

Where:

- `s_k` is the fair spread versus the stale index at funding step `k`
- `f(s_k)` is the funding paid over that interval, implied by Binance's funding rule

Interpretation:

- today’s spread plus the funding paid over the next interval should equal the
  spread justified one step later

That is the right gold version of "carry pulls the future event into the present."

## What the shadow reference should be

This is the other important upgrade.

The first rough model used raw `PAXG` as the shadow gold reference.

That is okay for intuition, but too crude for a reusable public model.

We tried two upgrades:

1. **Single-proxy transport**
   Anchor the last live Binance `XAU` index and transport it forward with
   `PAXG` returns.

2. **Multi-proxy basket**
   Map several live gold-token proxies into Binance `XAU` space during active
   hours, then average them.

The second version turned out to be more defensible and fit the archived
weekends better.

The current public model uses:

- Binance `PAXGUSDT`
- Bybit `XAUTUSDT`
- Bybit `PAXGUSDT`

The logic is:

1. Estimate how Binance `XAU` normally relates to each proxy during active hours.
2. Convert each proxy into "Binance `XAU` units" with a simple level map.
3. Take the equal-weight average of those mapped values as the shadow reference.

So instead of:

```text
shadow_live_ref = raw PAXG
```

we use something more like:

```text
shadow_live_ref_t = average(
    mapped Binance PAXG,
    mapped Bybit XAUT,
    mapped Bybit PAXG
)
```

Why this is better:

- it avoids pretending any one proxy is "the truth"
- it reduces exchange-specific noise
- it uses broad active-hours calibration rather than fitting directly to the
  weekend episodes
- it is simple enough that other traders can audit and reproduce it

## What the historical data says

In the archived sample we studied:

- weekend funding lined up strongly with `PAXG`-style weekend gold moves
- weekend funding lined up strongly with Binance `XAU` **mark** moves
- weekend funding did **not** line up with Binance `XAU` **index** moves inside
  the stale window

That tells us the key object is not the fixed index. It is the live shadow
reference and the premium/mark adjustment around it.

In other words:

> the market is trying to price where live weekend gold is, but only after
> subtracting the funding still left to transfer

## What the model captures

The public model captures:

- the stale-index event structure
- the funding interval and caps
- the fact that the weekend premium should amortize on a discrete grid
- a fixed, broad-sample calibration between several live gold-token proxies and
  Binance `XAU`
- the decomposition between baseline basis and event premium

It does **not** claim to predict every tick.

## What the model does not capture perfectly

No honest public note should hide the limitations.

This model still simplifies:

- the exact inactive-hours mark smoothing used by Binance
- the fact that even a three-proxy basket is not the full Binance XAU
  constituent basket
- the possibility that shadow-reference dynamics change in stressed conditions
- order-book microstructure and short-term panic repricing

So the model is best understood as:

- a structural fair-value framework
- a monitor for rich/cheap weekend pricing
- a disciplined way to separate baseline basis from event premium

It is **not** a promise of effortless arbitrage.

## How a trader should use it

The workflow is:

1. Compute the shadow live gold reference.
2. Estimate normal active-hours basis.
3. Compute the reopen target.
4. Discount that target by the remaining funding drag.
5. Compare actual Binance mark to fair mark.

That gives four useful numbers:

- `shadow_live_ref`
- `baseline_basis`
- `fair_target_reopen`
- `fair_mark_now`

And then the thing you care about:

```text
edge = actual_mark - fair_mark_now
```

If the edge is small, the market is probably just doing its job.

If the edge is large enough to clear:

- model uncertainty
- fees
- slippage
- and execution risk

then you may actually have a trade.

## Quick usage

Install dependencies:

```bash
uv add numpy pandas requests
```

Run the model:

```bash
python model_binance_weekend_fair_value.py
```

Notes:

- the package includes the raw Binance / Bybit proxy inputs needed by the model
- running the script regenerates the processed summary, curve, and current
  snapshot outputs
- current packaged inputs are refreshed through the current weekend

## How a trader can actually use it

The best way to use this model is as a **weekend relative-value /
mean-reversion signal**, not as a promise of easy arbitrage.

In practical terms, the model is doing something like:

```text
1. compute fair_target_reopen
2. compute fair_mark_now = fair_target_reopen - remaining_funding_drag
3. compare actual Binance mark to fair_mark_now
4. SELL if Binance is rich to fair
5. BUY if Binance is cheap to fair
```

So the practical workflow is:

1. Compute the live shadow gold basket.
2. Estimate the normal active-hours basis.
3. Compute the reopen target.
4. Discount that target by the remaining funding drag.
5. Compare actual Binance `XAUUSDT` mark to that current fair.

### A very important nuance

The historical fit of the upgraded basket model is about:

- `9.4 bps` overall MAE
- `6.1 bps` median absolute error

So a reasonable trader ladder is:

- `10 bps`: alert / watchlist
- `20-25+ bps`: maybe tradeable if proxy agreement is good and execution is clean
- larger than that if you expect to hold through reopen or during a stressed weekend

### The clean standalone weekend trade

The simplest expression is:

- short `XAUUSDT` when it is materially rich to `fair_mark_now`
- long `XAUUSDT` when it is materially cheap to `fair_mark_now`

Then manage risk around the mechanics:

- size smaller when the proxy basket is noisy
- size smaller when live funding is extreme
- size smaller when the mark is getting close to Binance's `±3%` inactive-mode limit
- be careful holding into the exact reset / reopen window

### What this trade is not

This is **not**:

- a pure arbitrage
- a pure "gold up / gold down" macro bet
- the same thing as trading raw `PAXG`

It is better described as:

- a fair-value fade around Binance's stale-index weekend regime

### Best conditions

This setup is strongest when:

- the three shadow components broadly agree
- the weekend move is meaningful but not disorderly
- Binance funding is elevated in the expected direction and decaying toward reopen
- the market is not pinned near the inactive-mode bounds

### Worst conditions

This setup is weakest when:

- a major macro or geopolitical headline is driving gap-risk repricing
- the proxy basket is diverging internally
- Binance's inactive-hours mark behavior is dominating short-term price action
- the trade only works if the model is exactly right into the reopen print

## Why this is educational

The deeper lesson is not just about gold.

It is about how to think whenever a market trades through an event where the
reference process is delayed, stale, or scheduled to change.

The general checklist is:

1. What is the live tradeable market?
2. What is the stale or delayed reference?
3. What cash transfer mechanism exists between now and the reset?
4. How much of the future event should already be in price today?

That is the same logic behind:

- options around expiry
- oracle-roll events
- stale-reference perps
- event-driven basis trades

## Final takeaway

The fair weekend price of Binance gold is **not**:

- the stale Binance index
- and it is also **not** just raw `PAXG`

It is better thought of as:

> **a calibrated live weekend gold basket, plus normal basis, minus the funding
> still left to transfer before Binance's stale reference catches up**

That is the clean conceptual bridge between the oil model and the Binance gold
model.
