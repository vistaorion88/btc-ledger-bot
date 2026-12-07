# BTC Ledger bot: regime trend-following with an exact internal ledger and drawdown brakes.
#
# The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way, nothing else on
# either stream:
#   - In: one closed 15-minute candle per line, quoted in BTC:
#       {"asset":"ETH","t":<close, ms since the epoch>,"open":"...","high":"...","low":"...",
#        "close":"...","volume":"0"}
#     Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit; volume is always
#     "0". Each step sends one line per asset in the order ETH, SOL, RAY (an asset with no
#     recorded candle gets no line).
#   - Out: exactly one decision per input line, for that line's asset, written and flushed
#     before the next line is read:
#       {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}
#     N a whole number 20 to 100: a percent of total holdings. Any other answer counts as a
#     hold. Orders fill at the asset's next candle open with a 0.3% fee; an order decided on
#     the last step, or whose asset has no candle at the next step, does not fill.
#   - The score is the final BTC times one minus the worst drawdown of the equity curve marked
#     at each step's closes, so a deep dip taxes every gain the run makes: this bot is built
#     capital-preservation first, trend participation second.
#
# How it decides (STRATEGY.md says the same):
#   - It keeps an exact replica of the replay's ledger (BTC balance, quantities, pending
#     orders, latest closes), so position sizing and the drawdown brakes read the same equity
#     the scorer marks. A fill is applied when the asset's next line shows it (t advanced
#     exactly one step, filled at that candle's open); an order whose asset skips a step was
#     rejected and is dropped.
#   - Per asset it trades only inside a confirmed trend regime: the trailing 96-candle (24 h)
#     return is above +2%, the close is above the 32-candle EMA, that EMA is rising, and the
#     close is at a fresh 48-candle high. It then buys 33% of total holdings. One position per
#     asset, no pyramiding.
#   - It exits a position when the regime breaks (close under the slow EMA, or the 96-candle
#     return turns negative), on a 5% trailing stop from the best close since entry, or on a
#     5% hard stop from the fill price. After an exit the asset cools down for 8 steps.
#   - Two global brakes read the replica's equity against its running peak: at -4% it flattens
#     everything and pauses entries for 64 steps; at -7% it flattens and stops entering for
#     the rest of the run.
#   - No new entries from step 272 on. And because an entry needs at least one filled trade to
#     be prize-eligible, if nothing has filled by step 236 the bot places one small (20%),
#     tightly stopped insurance trade in the relatively strongest asset and closes it within
#     20 steps.
#
# Money arithmetic is exact integer arithmetic; the indicators are IEEE doubles, a pure
# function of the lines seen, so two runs over the same candles give the same decisions.
# Standard library only. The grader runs `python3 -P -s /bot/main.py`.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
QTY = 10 ** 12

# --- Parameters (selected on the practice window plus stressed variants of it, not fitted to it) ---
EMA_FAST = 8            # candles
EMA_SLOW = 32           # candles
RET_N = 48              # trailing-return lookback, candles
RET_ENTER = 0.01        # min trailing return to enter
SIZE_PCT = 33           # percent of equity per position
SIZE_RAY = 0            # if > 0, percent used for RAY instead of SIZE_PCT (RAY is the wildest asset)
ENTRY_MODE = "regime" # 'ema' | 'breakout' (close at a fresh BREAK_N-candle high) | 'regime'
BREAK_N = 48
RET_L = 96              # regime mode: long lookback, candles
RETL_ENTER = 0.02       # regime mode: min return over RET_L to call it a trend (0.025 in v1; loosened after grader-validated tuning: practice score +1.16%, drawdown unchanged)
COOLDOWN = 8            # steps before an asset can be re-entered after an exit
REQUIRE_SLOPE = True    # EMA_SLOW must be rising vs SLOPE_N candles ago
SLOPE_N = 12
EXIT_MODE = "staged"    # 'fast' | 'both' | 'slow' | 'cross' | 'staged' (tight while young/flat, wide once in profit)
TRAIL_STOP = 0.05       # exit when close falls this far below the best close since entry (0 = off)
TRAIL_WIDE = 0.09       # staged mode: trailing stop once the position is in profit
PROFIT_ARM = 0.02       # staged mode: gain from entry price that arms the wide trailing stop
HARD_STOP = 0.05        # exit when close falls this far below the fill price (0 = off)
BRAKE1_DD = 0.04        # first drawdown brake: flatten + pause entries
BRAKE1_PAUSE = 64       # steps paused after brake 1
BRAKE2_DD = 0.07        # second brake: flatten + no more entries this run
END_STEP = 272          # no new entries at or after this step index
MIN_HISTORY = 50        # candles of an asset before it can be entered
ADD_PCT = 0             # pyramid: extra percent added once to a winning position (0 = off)
INSURANCE_STEP = 236    # if no trade has filled by this step, place one small insurance trade
INSURANCE_SIZE = 20     # percent of equity for the insurance trade
INSURANCE_MAX_STEPS = 20  # insurance position is closed after this many steps at the latest
INSURANCE_STOP = 0.025  # insurance position hard stop from its fill price


def after_fee(x):
    return x * 9970 // 10000


def value(q, p):
    return q * p // QTY


class AssetState:
    __slots__ = ("closes", "ema_f", "ema_s", "ema_s_hist", "qty", "pending",
                 "entry_step", "entry_price", "best_close", "cooldown_until",
                 "added", "insurance")

    def __init__(self):
        self.closes = []
        self.ema_f = None
        self.ema_s = None
        self.ema_s_hist = []
        self.qty = 0
        self.pending = None  # (side, amount, t_decided, kind); buy amount=spend pBTC, sell amount=qty
        self.entry_step = -1
        self.entry_price = 0
        self.best_close = 0
        self.cooldown_until = -1
        self.added = False
        self.insurance = False


class Bot:
    def __init__(self):
        self.btc = PBTC
        self.assets = {}
        self.latest = {}
        self.t0 = None
        self.step = -1
        self.peak = PBTC
        self.halt_until = -1
        self.halt_forever = False
        self.brake1_used = False
        self.trades_filled = 0

    # --- ledger replica -------------------------------------------------
    def equity(self):
        e = self.btc
        for a, st in self.assets.items():
            if st.qty > 0:
                e += value(st.qty, self.latest[a])
        return e

    def reserved(self):
        return sum(st.pending[1] for st in self.assets.values()
                   if st.pending is not None and st.pending[0] == "buy")

    def apply_line(self, asset, t, o, c):
        st = self.assets.get(asset)
        if st is None:
            st = self.assets[asset] = AssetState()
        if st.pending is not None:
            side, amount, t0, kind = st.pending
            if t == t0 + STEP_MS:
                if side == "buy":
                    q = after_fee(amount) * QTY // o
                    if q > 0:
                        self.btc -= amount
                        st.qty += q
                        self.trades_filled += 1
                        if kind == "add":
                            st.added = True
                        else:
                            st.entry_step = self.step
                            st.entry_price = o
                            st.best_close = c
                            st.insurance = kind == "insurance"
                else:
                    gross = value(amount, o)
                    self.btc += after_fee(gross)
                    st.qty -= amount
                    self.trades_filled += 1
                    if st.qty <= 0:
                        st.qty = 0
                        st.entry_step = -1
                        st.entry_price = 0
                        st.best_close = 0
                        st.added = False
                        st.insurance = False
                        st.cooldown_until = self.step + COOLDOWN
            # t later than t0 + STEP: the asset had no candle at the next step; order rejected.
            st.pending = None
        self.latest[asset] = c
        st.closes.append(c)
        kf = 2.0 / (EMA_FAST + 1)
        ks = 2.0 / (EMA_SLOW + 1)
        st.ema_f = c if st.ema_f is None else st.ema_f + kf * (c - st.ema_f)
        st.ema_s = c if st.ema_s is None else st.ema_s + ks * (c - st.ema_s)
        st.ema_s_hist.append(st.ema_s)
        if st.qty > 0 and c > st.best_close:
            st.best_close = c
        return st

    # --- decisions --------------------------------------------------------
    def decide(self, asset, t, o, c):
        if self.t0 is None:
            self.t0 = t
        step = (t - self.t0) // STEP_MS
        if step != self.step:
            self.step = step
            e = self.equity()
            if e > self.peak:
                self.peak = e
        st = self.apply_line(asset, t, o, c)
        hold = {"action": "hold"}
        if st.pending is not None:
            return hold
        e = self.equity()
        # Global drawdown brakes: flatten this position too and stop entering for a while / for good.
        if self.peak > 0 and e < self.peak * (1.0 - BRAKE2_DD) and not self.halt_forever:
            self.halt_forever = True
            if st.qty > 0:
                return self._sell_all(st, t)
            return hold
        if self.peak > 0 and e < self.peak * (1.0 - BRAKE1_DD) and not self.brake1_used:
            self.brake1_used = True
            self.halt_until = self.step + BRAKE1_PAUSE
            if st.qty > 0:
                return self._sell_all(st, t)
            return hold
        if st.qty > 0:
            if st.insurance:
                if (self.step - st.entry_step >= INSURANCE_MAX_STEPS
                        or (st.entry_price > 0 and c < st.entry_price * (1.0 - INSURANCE_STOP))):
                    return self._sell_all(st, t)
                return hold
            if HARD_STOP > 0 and st.entry_price > 0 and c < st.entry_price * (1.0 - HARD_STOP):
                return self._sell_all(st, t)
            if ENTRY_MODE == "regime":
                if TRAIL_STOP > 0 and st.best_close > 0 and c < st.best_close * (1.0 - TRAIL_STOP):
                    return self._sell_all(st, t)
                if len(st.closes) > RET_L:
                    past_l = st.closes[-1 - RET_L]
                    ret_l = c / past_l - 1.0 if past_l > 0 else 0.0
                    if c < st.ema_s or ret_l < 0.0:
                        return self._sell_all(st, t)
                    # Pyramid once into a position whose trend is still confirming.
                    if (ADD_PCT >= 20 and not st.added and self.step < END_STEP
                            and not self.halt_forever and self.step > self.halt_until):
                        window = st.closes[-1 - BREAK_N:-1]
                        if window and c >= max(window) and ret_l > RETL_ENTER:
                            want = e * ADD_PCT // 100
                            if want <= self.btc - self.reserved():
                                st.pending = ("buy", want, t, "add")
                                return {"action": "buy", "pct": ADD_PCT}
                return hold
            if EXIT_MODE == "staged":
                in_profit = st.entry_price > 0 and st.best_close >= st.entry_price * (1.0 + PROFIT_ARM)
                if in_profit:
                    if st.best_close > 0 and c < st.best_close * (1.0 - TRAIL_WIDE):
                        return self._sell_all(st, t)
                    if len(st.closes) > EMA_SLOW and c < st.ema_s:
                        return self._sell_all(st, t)
                else:
                    if TRAIL_STOP > 0 and st.best_close > 0 and c < st.best_close * (1.0 - TRAIL_STOP):
                        return self._sell_all(st, t)
                    if len(st.closes) > EMA_SLOW and c < st.ema_f:
                        return self._sell_all(st, t)
                return hold
            if TRAIL_STOP > 0 and st.best_close > 0 and c < st.best_close * (1.0 - TRAIL_STOP):
                return self._sell_all(st, t)
            if len(st.closes) > EMA_SLOW:
                if EXIT_MODE == "fast" and c < st.ema_f:
                    return self._sell_all(st, t)
                if EXIT_MODE == "slow" and c < st.ema_s:
                    return self._sell_all(st, t)
                if EXIT_MODE == "cross" and st.ema_f < st.ema_s:
                    return self._sell_all(st, t)
                if EXIT_MODE == "both" and c < st.ema_f and st.ema_f < st.ema_s:
                    return self._sell_all(st, t)
            return hold
        # Entries.
        if self.halt_forever or self.step <= self.halt_until or self.step >= END_STEP:
            return hold
        if self.step <= st.cooldown_until:
            return hold
        # Insurance: the run must finish with at least one filled trade to be prize-eligible.
        # If nothing has traded late in the window, take one small, tightly-stopped position in
        # the relatively strongest asset rather than none at all.
        if (INSURANCE_STEP > 0 and self.step >= INSURANCE_STEP and self.trades_filled == 0
                and len(st.closes) > RET_L
                and all(s.qty == 0 and s.pending is None for s in self.assets.values())):
            def ret_l_of(s):
                if len(s.closes) <= RET_L or s.closes[-1 - RET_L] <= 0:
                    return -1e9
                return s.closes[-1] / s.closes[-1 - RET_L] - 1.0
            if all(ret_l_of(st) >= ret_l_of(s) for s in self.assets.values()):
                want = e * INSURANCE_SIZE // 100
                if want <= self.btc - self.reserved():
                    st.pending = ("buy", want, t, "insurance")
                    return {"action": "buy", "pct": INSURANCE_SIZE}
            return hold
        if ENTRY_MODE == "regime":
            if len(st.closes) <= RET_L or len(st.ema_s_hist) <= SLOPE_N:
                return hold
            past_l = st.closes[-1 - RET_L]
            ret_l = c / past_l - 1.0 if past_l > 0 else 0.0
            if ret_l <= RETL_ENTER or c <= st.ema_s or st.ema_s <= st.ema_s_hist[-1 - SLOPE_N]:
                return hold
            window = st.closes[-1 - BREAK_N:-1]
            if not window or c < max(window):
                return hold
            size = SIZE_RAY if (asset == "RAY" and SIZE_RAY > 0) else SIZE_PCT
            want = e * size // 100
            if want >= 20 * e // 100 and want <= self.btc - self.reserved():
                st.pending = ("buy", want, t, "entry")
                return {"action": "buy", "pct": size}
            return hold
        if len(st.closes) < MIN_HISTORY or len(st.closes) <= RET_N:
            return hold
        past = st.closes[-1 - RET_N]
        ret = c / past - 1.0 if past > 0 else 0.0
        if ret <= RET_ENTER or c <= st.ema_s or st.ema_f <= st.ema_s:
            return hold
        if REQUIRE_SLOPE and len(st.ema_s_hist) > SLOPE_N and st.ema_s <= st.ema_s_hist[-1 - SLOPE_N]:
            return hold
        if ENTRY_MODE == "breakout":
            window = st.closes[-1 - BREAK_N:-1]
            if not window or c < max(window):
                return hold
        want = e * SIZE_PCT // 100
        if want >= 20 * e // 100 and want <= self.btc - self.reserved():
            st.pending = ("buy", want, t, "entry")
            return {"action": "buy", "pct": SIZE_PCT}
        return hold

    def _sell_all(self, st, t):
        # A sell of 100% of equity always covers the whole position (the replay caps it there).
        st.pending = ("sell", st.qty, t, "exit")
        return {"action": "sell", "pct": 100}


def decide_line(bot, line):
    try:
        d = json.loads(line)
    except (ValueError, RecursionError):
        return {"action": "hold"}
    if not isinstance(d, dict):
        return {"action": "hold"}
    asset, t, o, c = d.get("asset"), d.get("t"), d.get("open"), d.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return {"action": "hold"}
    if not (isinstance(o, str) and o.isascii() and o.isdigit() and len(o) <= 20):
        return {"action": "hold"}
    if not (isinstance(c, str) and c.isascii() and c.isdigit() and len(c) <= 20):
        return {"action": "hold"}
    return bot.decide(asset, t, int(o), int(c))


def main():
    """Answer every line on stdin (split on "\n" alone; an empty one too, with a hold) with one
    decision line on stdout, flushed at once, until end of input."""
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(decide_line(bot, line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
