# TrendLedger: a per-asset trend-following bot for the btc-ledger/v1 line protocol.
#
# The bot reads one closed 15-minute candle per line (prices in pBTC per whole unit, as decimal
# strings) and answers one decision per line for that line's asset: hold, or buy/sell a whole
# percent of total holdings. Orders fill at the open of the asset's next candle with a 0.3% fee,
# so every decision is made on closes and paid for at the next open: the strategy therefore trades
# only trends that are already established, never single-candle moves.
#
# Strategy (see STRATEGY.md for the full note):
#   - For each asset it keeps a fast and a slow exponential moving average of the close.
#   - An entry needs the trend to be real, not a blip: the close above the slow average, the fast
#     average above the slow one, and the slow average itself higher than SLOPE_LEN candles ago.
#     The buy is ENTER_PCT of total holdings, so the three assets together can be near fully in.
#   - A position is sold in full once the close falls BAND_OUT under the slow average: the exit
#     band sits well below the entry line, so ordinary noise inside a trend does not shake the
#     bot out and cost it the two fills' fees.
#   - A portfolio brake watches the bot's own equity curve (mirrored from the fills it can see):
#     a drawdown of BRAKE_PCT or more from the peak flattens everything and pauses new buys for
#     COOLDOWN steps, so one bad stretch cannot compound into the score's drawdown term.
#   - No orders on the last step (they could never fill) and no fresh buys in the last steps.
#
# The bot mirrors the ledger (BTC balance, quantities, pending orders) with the same integer
# arithmetic the replay uses, only so it knows what it holds and what its equity is; the replay
# itself computes every fill. All state derives from the candle lines alone, in order, so two
# runs over the same candles give the same decisions byte for byte. Standard library only.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
FEE_NUM = 9970  # a fill keeps 9970/10000 of the gross; the rest is the 0.3% fee

FAST_SPAN = 12       # fast EMA length, in candles
SLOW_SPAN = 96       # slow EMA length, in candles (a full day)
ENTER_PCT = 33       # size of one entry, percent of total holdings
BRAKE_PCT = 5        # equity drawdown from the peak, percent, that trips the brake
COOLDOWN = 16        # steps the brake blocks new buys for
LAST_BUY_STEP = 280  # no fresh buys decided on or after this step (0-based)
TOTAL_STEPS = 288    # the window's steps; orders on the last one never fill

BAND_IN = 10         # entry margin over the slow average, in hundredths of a percent
BAND_OUT = 80        # exit margin under the slow average, in hundredths of a percent
SLOPE_LEN = 24       # candles back the slow average must have risen over for an entry


def after_fee(x):
    return x * FEE_NUM // 10000


def value(qty, price):
    return qty * price // PBTC


class Asset:
    """One asset's view: its candle closes, the two averages, what it holds, its waiting order."""

    def __init__(self):
        self.closes = 0
        self.ema_fast = None
        self.ema_slow = None
        self.slow_hist = []      # the slow average's recent values, for the slope check
        self.qty = 0             # units held, in 10^-12 of the asset (mirror)
        self.pending = None      # (side, spend_or_qty, decided t) waiting to fill


class Bot:
    def __init__(self):
        self.assets = {}
        self.btc = PBTC          # mirrored BTC balance
        self.latest = {}         # asset -> latest close seen
        self.step = -1           # current step index (distinct candle closes)
        self.last_t = None
        self.peak = PBTC         # mirrored equity peak
        self.cooldown_until = -1

    # -- the mirrored ledger -------------------------------------------------
    def equity(self):
        e = self.btc
        for name, a in self.assets.items():
            if a.qty > 0 and name in self.latest:
                e += value(a.qty, self.latest[name])
        return e

    def resolve_pending(self, asset, t, open_):
        """Apply the fill of the order decided on this asset's previous candle, if this candle is
        the very next step; a later candle means the order found no candle and was rejected."""
        a = self.assets[asset]
        if a.pending is None:
            return
        side, amount, decided_t = a.pending
        a.pending = None
        if t != decided_t + STEP_MS:
            return
        if side == "buy":
            qty = after_fee(amount) * PBTC // open_
            if qty > 0:
                self.btc -= amount
                a.qty += qty
        else:
            self.btc += after_fee(value(amount, open_))
            a.qty -= amount

    # -- the decision ---------------------------------------------------------
    def decide(self, line):
        try:
            c = json.loads(line)
        except ValueError:
            return {"action": "hold"}
        if not isinstance(c, dict):
            return {"action": "hold"}
        asset, t = c.get("asset"), c.get("t")
        open_s, close_s = c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return {"action": "hold"}
        if not (isinstance(open_s, str) and open_s.isdigit() and isinstance(close_s, str) and close_s.isdigit()):
            return {"action": "hold"}
        open_, close = int(open_s), int(close_s)
        if len(open_s) > 20 or len(close_s) > 20:
            return {"action": "hold"}

        if t != self.last_t:
            self.step += 1
            self.last_t = t
        a = self.assets.setdefault(asset, Asset())
        self.resolve_pending(asset, t, open_)
        self.latest[asset] = close

        # averages over the closes, seeded by the first close seen
        a.closes += 1
        if a.ema_fast is None:
            a.ema_fast = a.ema_slow = float(close)
        else:
            kf = 2.0 / (FAST_SPAN + 1)
            ks = 2.0 / (SLOW_SPAN + 1)
            a.ema_fast += kf * (close - a.ema_fast)
            a.ema_slow += ks * (close - a.ema_slow)
        a.slow_hist.append(a.ema_slow)
        rising = len(a.slow_hist) > SLOPE_LEN and a.slow_hist[-1] > a.slow_hist[-1 - SLOPE_LEN]

        eq = self.equity()
        if eq > self.peak:
            self.peak = eq
        brake = self.peak > 0 and eq * 100 <= self.peak * (100 - BRAKE_PCT)
        if brake and self.step > self.cooldown_until:
            self.cooldown_until = self.step + COOLDOWN
        cooling = self.step <= self.cooldown_until

        last_step = self.step >= TOTAL_STEPS - 1
        slow = a.ema_slow
        enter = close * 10000 > slow * (10000 + BAND_IN) and a.ema_fast > slow and rising
        leave = close * 10000 < slow * (10000 - BAND_OUT)
        if a.qty > 0 and (brake or leave):
            # flatten on the brake, or leave when the trend that carried the position is over
            qty = self.equity() * PBTC // close
            if qty > 0 and not last_step:
                sell_qty = qty if qty < a.qty else a.qty
                a.pending = ("sell", sell_qty, t)
                return {"action": "sell", "pct": 100}
            return {"action": "hold"}
        if a.qty == 0 and a.pending is None and enter and not cooling \
                and not last_step and self.step < LAST_BUY_STEP and a.closes > SLOW_SPAN:
            spend = self.equity() * ENTER_PCT // 100
            waiting = sum(x.pending[1] for x in self.assets.values()
                          if x.pending is not None and x.pending[0] == "buy")
            if spend > 0 and spend <= self.btc - waiting:
                a.pending = ("buy", spend, t)
                return {"action": "buy", "pct": ENTER_PCT}
        return {"action": "hold"}


def main():
    bot = Bot()
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
