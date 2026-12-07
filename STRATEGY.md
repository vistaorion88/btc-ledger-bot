# Strategy

The score is `final BTC x (1 - worst drawdown)`, with the drawdown read off the equity curve
marked at each step's closes. A deep dip therefore taxes every gain the run makes, so this bot
is built capital-preservation first and trend participation second. It never shorts and never
uses leverage; when no asset is in a confirmed uptrend it simply holds BTC.

## The ledger replica

The bot mirrors the replay's own bookkeeping exactly: BTC balance, per-asset quantities,
pending orders, and each asset's latest close, all in integer pBTC. A decision's order is
recorded as pending; when the asset's next line arrives with `t` advanced exactly one step,
the order is settled at that candle's open with the 0.3% fee, exactly as the replay fills it.
If the asset's next line is later than that, the asset had no candle at the next step and the
order was rejected, so the pending record is dropped. Sizing and the drawdown brakes below
read equity from this replica — the same quantity the scorer marks.

## Entries: a confirmed trend regime, per asset

An asset (ETH, SOL or RAY, each quoted in BTC) becomes tradable only when all of these hold
on its candle line:

- the trailing return over the last 96 candles (24 hours) is greater than +2.5%;
- the close is above the 32-candle exponential moving average;
- that EMA is rising compared with 12 candles ago;
- the close is at a fresh 48-candle (12-hour) high.

Then the bot buys 33% of total holdings in that asset. One position per asset, no pyramiding,
and at most the cash on hand is ever committed (a buy that would exceed the BTC balance less
pending buy spends is not sent). No new entries are placed from step 272 of 288 on, and after
an exit an asset cools down for 8 steps before it can be entered again.

## Exits

A position is sold in full (a sell of 100% of holdings, which the replay caps at the whole
position) when any of these fires:

- regime break: the close falls under the 32-candle EMA, or the 96-candle trailing return
  turns negative;
- trailing stop: the close falls 5% below the best close since entry;
- hard stop: the close falls 5% below the fill price.

## Global drawdown brakes

The replica's equity is tracked against its running peak on every step:

- at a 4% drawdown the bot flattens every position and pauses new entries for 64 steps
  (this brake fires at most once per run);
- at a 7% drawdown it flattens everything and stops entering for the rest of the run.

## The insurance trade

An entry is prize-eligible only with at least one filled trade of its own. If nothing has
filled by step 236 — a window in which no asset ever confirmed a trend — the bot places one
small trade instead of none: 20% of equity in whichever of the three assets has the least
weak trailing 96-candle return, closed on a 2.5% stop or after 20 steps at the latest.

## Determinism

All money arithmetic is integer arithmetic. The indicators are IEEE double functions of the
candle closes only — no clock, no randomness, no state outside the lines read — so two runs
over the same candles produce the same decisions.
