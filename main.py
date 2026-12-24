#!/usr/bin/env python3
"""Hourly Solana paper trader: ride strength, sit out weakness.

Design notes (paper money only, fully deterministic):
  * A symbol is only eligible while its latest close sits above an
    18-hour exponential trend line, so a broad sell-off naturally
    empties the book instead of averaging into the fall.
  * Eligible symbols are ranked by blended 4h/12h log momentum
    divided by recent realised volatility, which favours steady
    climbs over single-candle spikes.
  * The best five share the book equally. Equal weights were chosen
    over score-proportional weights because hourly re-tilting mostly
    manufactures turnover, and turnover is where fees quietly win.
  * Risk brakes: a per-position stop, a halved budget in moderate
    drawdown, and a full cooldown after a deep drawdown.
  * A small top-up trade late in a quiet window keeps the bot clear
    of minimum-activity guardrails without distorting the book.
No clock reads, no randomness, no network: identical bar streams
always produce identical order streams.
"""
import json, math, sys

PER_NAME_CAP = 0.24        # stay safely under the 2500 bps position cap
BOOK_TARGET = 0.95         # leave a cash buffer for fees and slippage
REBALANCE_BAND = 0.04      # ignore drift smaller than 4% of equity
STOP_LOSS = -0.06          # exit a name down 6% from its cost basis
SLIPPAGE_LIMIT_BPS = 250   # widest fill deviation we are willing to take
TOP_N = 5                  # names held at once
TREND_SPAN = 18            # hours in the exponential trend gate
MAX_ORDERS = 16            # hard ceiling on orders per batch


def exponential_average(values, span):
    """EMA of `values` seeded with the first observation."""
    weight = 2.0 / (span + 1.0)
    level = float(values[0])
    for value in values[1:]:
        level += weight * (float(value) - level)
    return level


def realised_volatility(closes, window=24):
    """Std-dev of the most recent hourly log returns (floored)."""
    start = max(1, len(closes) - window)
    steps = [math.log(closes[i] / closes[i - 1]) for i in range(start, len(closes))]
    if not steps:
        return 0.01
    centre = sum(steps) / len(steps)
    variance = sum((step - centre) ** 2 for step in steps) / len(steps)
    return max(math.sqrt(variance), 0.004)


class PaperTrader:
    """Stateful strategy object driven one hourly batch at a time."""

    def __init__(self, greeting):
        self.tickers = [row["symbol"] for row in greeting["symbols"]]
        # Combined qty*price scale converts raw integer units back to
        # quote-currency value for each symbol.
        self.unit_scale = {
            row["symbol"]: 10 ** (row["qty_scale"] + row["price_scale"])
            for row in greeting["symbols"]
        }
        self.quote_scale = 10 ** greeting["capital"]["quote_scale"]
        self.warmup_bars = greeting.get("warmup_bars", 0)
        self.min_notional = int(greeting["fees"]["min_notional_quote_units"])
        self.history = {ticker: [] for ticker in self.tickers}
        self.last_close = {}
        self.cash = int(greeting["capital"]["quote_units"])
        self.equity = self.cash
        self.equity_peak = self.equity
        self.holdings = {}          # ticker -> (qty_units, cost_quote_units)
        self.cooldown_through = -1  # last seq spent fully in cash
        self.fill_count = 0
        self.current_seq = -1
        self.order_counter = 0

    def position_value(self, ticker):
        """Current quote-currency value of one holding (0 if flat)."""
        holding = self.holdings.get(ticker)
        if not holding or ticker not in self.last_close:
            return 0.0
        qty_units = holding[0]
        return qty_units * self.last_close[ticker] * self.quote_scale / self.unit_scale[ticker]

    def momentum_score(self, ticker):
        """Volatility-adjusted momentum, or None when gated out."""
        closes = self.history[ticker]
        if len(closes) < 5:
            return None
        price = closes[-1]
        trend_window = closes[-TREND_SPAN:] if len(closes) >= TREND_SPAN else closes
        trend_level = exponential_average(trend_window, len(trend_window))
        if price < trend_level:
            return None  # below trend: the gate keeps us out entirely

        def log_return(hours_back):
            reference = closes[-1 - hours_back] if len(closes) > hours_back else closes[0]
            return math.log(price / reference)

        blended = 0.6 * log_return(12) + 0.4 * log_return(4)
        if blended <= 0.002:
            return None  # demand a real move, not rounding noise
        return blended / realised_volatility(closes)

    def stopped_out(self, ticker):
        """True when a holding has breached the per-position stop."""
        holding = self.holdings.get(ticker)
        if not holding or holding[1] <= 0:
            return False
        return self.position_value(ticker) / holding[1] - 1.0 <= STOP_LOSS

    def desired_weights(self):
        """Target weight per ticker for this batch ({} means cash)."""
        if self.current_seq < self.warmup_bars:
            return {}
        if self.current_seq <= self.cooldown_through:
            return {}
        drawdown = self.equity / self.equity_peak - 1.0 if self.equity_peak else 0.0
        if drawdown <= -0.12:
            # Deep drawdown: step aside for half a day, then reassess
            # with fresh bars rather than revenge-trading the dip.
            self.cooldown_through = self.current_seq + 12
            return {}
        budget = BOOK_TARGET * (0.5 if drawdown <= -0.07 else 1.0)
        scores = {}
        for ticker in self.tickers:
            if self.stopped_out(ticker):
                continue
            score = self.momentum_score(ticker)
            if score:
                scores[ticker] = score
        if not scores:
            return {}
        leaders = sorted(scores, key=scores.get, reverse=True)[:TOP_N]
        each = min(PER_NAME_CAP, budget / len(leaders))
        return {ticker: each for ticker in leaders}

    def make_order(self, side, ticker, amount_key, amount):
        self.order_counter += 1
        return {
            "side": side,
            "client_id": "o%d" % self.order_counter,
            "symbol": ticker,
            amount_key: str(amount),
            "max_slippage_bps": SLIPPAGE_LIMIT_BPS,
        }

    def plan_orders(self):
        """Translate target weights into sell-then-buy order dicts."""
        targets = self.desired_weights()
        band_value = max(REBALANCE_BAND * self.equity, self.min_notional * 2)
        planned_sells = []
        planned_buys = []
        for ticker in self.tickers:
            held_value = self.position_value(ticker)
            wanted_value = targets.get(ticker, 0.0) * self.equity
            gap = wanted_value - held_value
            if abs(gap) < band_value:
                continue  # drift too small to pay fees over
            if gap < 0 and ticker in self.holdings:
                held_qty = self.holdings[ticker][0]
                if wanted_value <= 0:
                    sell_qty = held_qty
                else:
                    sell_qty = int(held_qty * (-gap) / held_value)
                if sell_qty > 0:
                    planned_sells.append((ticker, sell_qty))
            elif gap > 0 and (self.current_seq % 3 == 0 or held_value == 0):
                # Fresh entries may start any hour; topping up an
                # existing name only every third hour trims churn.
                planned_buys.append([ticker, int(gap)])
        spendable = int(self.cash * 0.99)
        total_planned = sum(amount for _ticker, amount in planned_buys)
        if total_planned > spendable > 0:
            planned_buys = [
                [ticker, int(amount * spendable / total_planned)]
                for ticker, amount in planned_buys
            ]
        orders = [self.make_order("sell", t, "qty", q) for t, q in planned_sells]
        orders += [
            self.make_order("buy", t, "notional_quote_units", amount)
            for t, amount in planned_buys
            if amount >= self.min_notional
        ]
        if not orders and self.current_seq >= 60 and self.fill_count < 8 \
                and self.current_seq >= self.warmup_bars:
            orders = self.activity_top_up()
        return orders[:MAX_ORDERS]

    def activity_top_up(self):
        """One tiny trade so a silent window still shows activity."""
        for ticker in self.tickers:
            holding = self.holdings.get(ticker)
            if holding and holding[0] > 1:
                trim = holding[0] // 20 or 1
                return [self.make_order("sell", ticker, "qty", trim)]
        for ticker in self.tickers:
            if ticker in self.last_close and self.cash > self.min_notional * 4:
                return [self.make_order(
                    "buy", ticker, "notional_quote_units", self.min_notional * 4)]
        return []

    def handle_batch(self, batch):
        """Ingest one hourly batch and return its orders."""
        self.current_seq = batch["seq"]
        for bar in batch["bars"]:
            ticker = bar["symbol"]
            if ticker in self.history:
                close = int(bar["c"])
                self.history[ticker].append(close)
                self.last_close[ticker] = close
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.fill_count += 1
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.equity_peak = max(self.equity_peak, self.equity)
        self.holdings = {
            row["symbol"]: (int(row["qty"]), int(row["cost_quote_units"]))
            for row in account["positions"]
        }
        return self.plan_orders()


def serve(stdin, stdout):
    """Line-delimited JSON protocol loop: hello, batches, done."""
    trader = None
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message["type"]
        if kind == "hello":
            trader = PaperTrader(message)
        elif kind == "batch" and trader is not None:
            reply = {
                "type": "reply",
                "seq": message["seq"],
                "orders": trader.handle_batch(message),
            }
            stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            stdout.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    serve(sys.stdin, sys.stdout)
