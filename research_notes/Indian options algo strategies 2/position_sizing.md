# Advanced Position Sizing for Small Indian Options Accounts (1-5 Lakh)

## Kelly Criterion for Options Trading

### Takeaway
Kelly criterion provides mathematically optimal geometric growth but requires accurate edge estimation, which is inherently difficult for options. Half-Kelly or quarter-Kelly is the practical standard, trading ~25% of growth rate for ~50% less volatility.

### Cited Findings
- Core Kelly formula: f* = (bp - q) / b, where b = payoff odds, p = win probability, q = 1-p. For options, this simplifies to f* = (win_rate / avg_loss_ratio) - (loss_rate / avg_win_ratio) — [StockAlarm Guide](https://pro.stockalarm.io/blog/kelly-criterion-position-sizing-guide)
- Options-specific Kelly requires numerical integration over lognormal distribution rather than the simplified gambling formula, because option payoffs are not binary — [FlashAlpha Calculator](https://flashalpha.com/tools/kelly-criterion-calculator)
- Kelly requires an edge — a difference between your view and market pricing. Options are priced under risk-neutral assumptions where stock drifts at risk-free rate, so the "edge" is your alpha over implied pricing — [FlashAlpha](https://flashalpha.com/concepts/kelly-criterion)
- Ed Thorp advises half-Kelly (f*/2) as practical optimum: achieves ~75% of full Kelly growth with ~50% of the volatility — [LuxAlgo](https://www.luxalgo.com/library/concept/kelly-criterion/)
- Thorp warns: "In the real world, you never know your exact edge. If you overestimate and bet full Kelly, you're actually betting above the true Kelly" — [RyanOConnellFinance](https://ryanoconnellfinance.com/kelly-criterion/)
- MacLean, Thorp & Ziemba paper: standard Kelly approximation is poor when assets are far from lognormal (which derivatives often are), and Kelly wagers may be very large — [Berkeley Paper](https://www.stat.berkeley.edu/~aldous/157/Papers/Good_Bad_Kelly.pdf)
- If edge estimation carries wide error, even half-Kelly can be too large — [ElearnMarkets](https://elearnmarkets.com/school/units/hedge-fund-market-wizard/edward-thorp-the-innovator)

### Inferences
- For Indian index options algo trading, estimating edge requires: (a) measuring historical win rate of the strategy, (b) computing average win/loss ratio from backtests, (c) applying Kelly formula, then (d) scaling down to quarter-Kelly (f*/4) given high estimation uncertainty
- Practical Kelly for a 60% win-rate strategy with 1.5:1 reward-risk: f* = 0.60 - (0.40/1.5) = 0.333. Half-Kelly = 16.7%. Quarter-Kelly = 8.3%. For a 1L account, quarter-Kelly = Rs 8,300 risk per trade
- Kelly is most useful as an upper bound — never size above it, and size well below it in practice

### Gaps
- No source provided a validated Kelly implementation specifically for Indian index options with SPAN margin constraints
- No empirical study found comparing Kelly variants (half, quarter, eighth) on NIFTY/BANKNIFTY option strategies

---

## Fixed Fractional vs Fixed Ratio vs Optimal f

### Takeaway
Fixed fractional (1-2% risk per trade) is the safest and most practical for small accounts. Optimal f maximizes geometric growth but produces severe drawdowns. Fixed ratio (Ryan Jones) scales position count with accumulated profit and suits futures/options contract trading.

### Cited Findings
- **Fixed fractional:** Risk 1-2% of account per trade. On Rs 5,00,000, that is Rs 2,500 to Rs 10,000 per trade — [OneTradeJournal](https://onetradejournal.com/learn/position-sizing-strategies); [Sahi](https://www.sahi.com/blogs/position-sizing-fno-trading-india-guide)
- **Optimal f (Vince):** Determines the fraction of capital to risk per trade that maximizes geometric growth rate over a series of trades — [LuxAlgo](https://www.luxalgo.com/library/concept/optimal-f/)
- Optimal f formula: iteratively find f in [0,1] that maximizes TWR = Product of (1 + f * (-trade_i / largest_loss)) for all trades. Largest loss is used as the normalizer — [TradingView Script](https://de.tradingview.com/script/b4HV7iJR-Optimal-F-by-Ralph-Vince-Position-Sizing-and-Risk-Analysis/)
- Many traders compute optimal f then trade at 25% of it ("fractional f") — "Half F, or 50% of calculated Optimal F, is an attractive practical compromise" attributed to Vince — [TradingView](https://de.tradingview.com/script/b4HV7iJR-Optimal-F-by-Ralph-Vince-Position-Sizing-and-Risk-Analysis/)
- Sizing slightly below optimal f still produces near-maximum TWR; sizing much above it produces catastrophic losses — [NexusFi](https://nexusfi.com/a/risk-management/optimal-f-position-sizing)
- **Fixed ratio (Ryan Jones):** Scales size with accumulated profit via a "delta" parameter. You start with 1 contract and add 1 more when accumulated profit reaches the delta. No trade-distribution estimate needed — [AussieStockForums](https://aussiestockforums.com/threads/fixed-ratio-trading.14269)
- Fixed ratio formula: Contracts = (1 + sqrt(1 + 8 * P / delta)) / 2, where P = accumulated profit, delta = profit needed per contract increment

### Inferences
- **For 1L account:** Fixed fractional at 2% = Rs 2,000 risk per trade. With NIFTY lot of 65 and a 30-point stop, loss = 65 * 30 = Rs 1,950. This barely fits 1 lot. At 1%, you can't even trade 1 lot with a 30-point stop
- **For 5L account:** 2% = Rs 10,000 risk. With 65-lot NIFTY and 100-point stop, loss = Rs 6,500 per lot. Can trade 1 lot comfortably. With 30-point stop (Rs 1,950/lot), can potentially trade up to 5 lots
- Optimal f is theoretically superior but impractical for small accounts — the drawdowns (often 50-80% of peak) would wipe out a 1L account psychologically and practically
- Fixed ratio is well-suited for options because it naturally handles the discrete lot-size constraint — you add lots as profit accumulates
- **Recommendation for Omega:** Start with fixed fractional at 2% (max 3% for high-conviction signals), graduate to fixed ratio once account grows past 3L

---

## Anti-Martingale Position Sizing

### Takeaway
Anti-martingale (increasing size after wins, decreasing after losses) works naturally through fixed-percentage sizing and produces positively skewed outcomes, but it exposes you to large losses when winning streaks end.

### Cited Findings
- Anti-martingale doubles position after each win and resets to base after a loss. Also called paroli or "press" system — [SuperMoney](https://www.supermoney.com/encyclopedia/anti-martingale-system)
- Fixed-percentage equity sizing is a gentle anti-martingale: trade sizes grow with account after wins and shrink after losses automatically — [LuxAlgo](https://www.luxalgo.com/library/concept/martingale-anti-martingale/)
- Anti-martingale produces many small losses and occasional large wins (positive skew). Neither martingale nor anti-martingale changes the underlying odds — only the shape of outcomes — [LuxAlgo](https://www.luxalgo.com/library/concept/martingale-anti-martingale/)
- Risk: larger positions after a winning streak lead to significant losses if market reverses. Recovery is slow since positions shrink after losses — [ForexOp](https://forexop.com/anti-martingale-trading-system/)

### Inferences
- For the Omega doubling strategy (1L->2L->4L->8L), anti-martingale aligns naturally: as account grows, position sizes grow proportionally
- The danger is well-known: a big loss after a winning streak gives back multiple prior wins. Mitigation: use a ratchet — lock in gains by only increasing size when account hits a new high-water mark, not after every single win
- **Practical approach for Omega:** Use fixed 2% of current equity (natural anti-martingale). Add an aggressive mode at 3% when account is above its 20-trade moving average, and drop to 1% when below it

---

## Correlation-Adjusted Sizing for Multiple Positions

### Takeaway
When holding multiple NIFTY/BANKNIFTY positions simultaneously, treat highly correlated positions (rho > 0.70) as a single combined position for risk budgeting, and scale individual sizes down by 1/sqrt(1+rho).

### Cited Findings
- Core principle: if three trades share one driver, practical exposure is roughly a single position at triple size — one adverse move hits all — [NexusFi](https://nexusfi.com/a/risk-management/correlation-adjusted-position-sizing)
- Treat positions with 30-day rolling correlation above 0.70 as a single position for sizing purposes — [NexusFi](https://nexusfi.com/a/risk-management/correlation-adjusted-position-sizing)
- Correlation-adjusted size formula: Adjusted_size = Raw_size x 1/sqrt(1+rho) — [NexusFi](https://nexusfi.com/a/risk-management/correlation-adjusted-position-sizing)
- Zero correlation doesn't remove simultaneous-loss risk: three uncorrelated 50% win-rate positions have 12.5% chance all three lose in same session (0.5^3) — [JournalPlus](https://journalplus.co/mistakes/ignoring-correlation-risk)
- Correlations rise in crises, so historical correlation understates true co-movement in stress — [NexusFi](https://nexusfi.com/a/risk-management/correlation-adjusted-position-sizing)

### Inferences
- NIFTY and BANKNIFTY are highly correlated (typically rho > 0.85). Holding 1 NIFTY lot + 1 BANKNIFTY lot simultaneously is NOT diversification — it's roughly 1.85x the exposure of a single position
- For Omega running 2-3 concurrent positions: if all are index options, total risk budget should be treated as ~1.5x a single position, not 2-3x
- **Practical formula for Omega with 2 positions on correlated indices (rho=0.85):**
  - Raw risk per position: 2% each = 4% total
  - Adjusted: 4% * 1/sqrt(1+0.85) = 4% * 0.735 = 2.94% total
  - So size each position at ~1.47% instead of 2%
- True diversification for a small account means trading different expiry structures or directions, not just different strikes

### Gaps
- No source provided NIFTY-BANKNIFTY specific correlation data over recent periods
- The 1/sqrt(1+rho) formula is a practitioner heuristic from NexusFi, not an academically validated formula

---

## Drawdown-Based Position Sizing

### Takeaway
Cut position sizes during drawdowns using tiered rules (e.g., -25% size at 10% drawdown, -50% at 15%, -75% at 20%), and restore gradually. This produces shallower drawdowns but slower recovery — a worthwhile trade for small accounts where survival matters most.

### Cited Findings
- **Turtle Traders rule:** Cut unit size by 20% for every 10% drawdown. Example: 2% base unit, 11% drawdown -> unit becomes 1.6% (2.0 x 80%) — [TurtleTrader](https://www.turtletrader.com/recovery/)
- **Moving average rule:** Full size when account above 20-trade moving average; reduce when below — [Macro Ops](https://operators.macro-ops.com/wp-content/uploads/2017/06/Position-Sizing-and-Drawdowns.pdf)
- **Tiered protocol:** 10-15% drawdown -> cut size by 25-50%. Deeper drawdowns -> cut to 25% of normal — [Edgeful](https://www.edgeful.com/blog/posts/what-is-drawdown-in-trading); [TradeZella](https://www.tradezella.com/blog/drawdown-management)
- **Trade-off:** Both moving-average and threshold methods reduce drawdown depth but increase drawdown duration, since winning trades during recovery use smaller size — [NexusFi](https://nexusfi.com/a/risk-management/equity-curve-trading)
- Recovery math: 20% drawdown needs 25% gain to recover. 50% drawdown needs 100% gain — [Edgeful](https://www.edgeful.com/blog/posts/what-is-drawdown-in-trading)

### Inferences
- **Proposed drawdown tiers for Omega (1L account):**
  - 0-5% DD (Rs 0-5K loss): Full size (2% risk per trade)
  - 5-10% DD (Rs 5K-10K loss): Reduce to 1.5% risk
  - 10-15% DD (Rs 10K-15K loss): Reduce to 1% risk
  - 15-20% DD (Rs 15K-20K loss): Reduce to 0.5% risk (survival mode)
  - >20% DD (>Rs 20K loss): Stop trading, review strategy
- **For 5L account:** Same percentages but absolute numbers are 5x larger, giving more breathing room
- The 20-trade moving average rule is elegant for algo implementation: compare current equity to MA(20 trades), go defensive when below
- Pyramiding during winning streaks: only add to positions when account is at new equity high AND the current trade is already profitable. Never add to a losing position

### Gaps
- No empirical backtest found comparing drawdown-based sizing methods specifically on NIFTY/BANKNIFTY options strategies

---

## Indian Market Specifics: Lot Sizes, Margins, and Costs

### Takeaway
Current lot sizes (NIFTY 65, BANKNIFTY 30) and margin requirements (Rs 1.6-2.3L per short option lot) severely constrain small accounts. A 1L account can only buy options (premium-only risk). Selling options requires at minimum 2-3L. Transaction costs (STT at 0.15%, exchange fees) eat 10-15 points of edge on NIFTY per round trip.

### Cited Findings
- **Lot sizes (effective Jan 2026):** NIFTY: 65 (from 75). BANKNIFTY: 30 (from 35). FINNIFTY: 60. MIDCPNIFTY: 120 — [Sahi](https://www.sahi.com/blogs/nifty-lot-size-2026-bank-nifty-sensex); NSE circular FAOP70616
- **Short option margins (normal day):** NIFTY: Rs 1.6-1.9 lakh per lot. BANKNIFTY: Rs 1.7-2.1 lakh per lot — [Aliceblue](https://aliceblueonline.com/blog/fo-margin-requirements-india-2026)
- **Short option margins (expiry day):** NIFTY: Rs 2.0-2.3 lakh. BANKNIFTY: Rs 2.1-2.6 lakh. Extra 2% ELM on expiry (total ELM = 4%) — [Aliceblue](https://aliceblueonline.com/blog/fo-margin-requirements-india-2026)
- **Option buying:** No margin required, only premium. A 1L account can buy options up to the premium cost — [Aliceblue](https://aliceblueonline.com/blog/fo-margin-requirements-india-2026)
- **Margin formula:** Total Margin = SPAN (8-10% of notional) + ELM (2% base, 4% on expiry) + Exposure Margin — [Aliceblue](https://aliceblueonline.com/blog/fo-margin-requirements-india-2026)
- **50:50 cash rule (April 2026):** At least 50% of margin must be cash/cash equivalents — [Aliceblue](https://aliceblueonline.com/blog/fo-margin-requirements-india-2026)
- **STT (April 2026):** Options: 0.15% on premium (up from 0.10%). Futures: 0.05% (up from 0.02%). Exercised options: 0.15% — [Bigul](https://bigul.co/blog/option-trading/fo-trading-gets-costlier-in-2026-new-stt-rates-explained); [Aliceblue](https://aliceblueonline.com/blog/stt-securities-transaction-tax-fo-2026)
- **Cost impact:** Total cost per NIFTY lot round trip rose from ~Rs 392 to ~Rs 837 post STT hike. Breakeven moved from ~6 points to ~13 points — [AngelOne](https://oga-prod.angelone.in/news/market-updates/stt-hike-on-f-o-trade-effective-today-april-1-check-revised-stt-on-nifty-50-lot)
- **Exchange fees:** BSE: Rs 5 per Rs 1 lakh turnover. NSE: Rs 36 per Rs 1 lakh turnover — [Pulse](https://www.pulse.bot/options-derivatives/news/stt-hike-impacts-equity-derivatives-trading-bse-cuts-charges-to-enhance-liquidity-9ab56ce4-2a96-4beb-a1ee-f09de00e6ca8/)

### Inferences
- **1L account reality:**
  - Can only BUY options (no selling — margin requirement exceeds entire account)
  - Budget per trade at 2% risk: Rs 2,000. This is the max premium you should pay per position
  - At NIFTY 24,000, an ATM CE/PE premium ~200-300 pts = Rs 13,000-19,500 per lot. CANNOT afford 1 NIFTY lot
  - OTM options at 50-80 pts = Rs 3,250-5,200 per lot. Can afford 1 lot but exceeds 2% risk limit
  - BANKNIFTY ATM at 300-500 pts * 30 = Rs 9,000-15,000 per lot. Also exceeds 2% risk
  - **Bottom line:** A 1L account is severely constrained. Must trade far OTM options or accept higher per-trade risk (5-10% of capital per lot)
- **5L account reality:**
  - Can buy ATM NIFTY/BANKNIFTY options (1 lot)
  - Can sell 1 lot of NIFTY options with margin (needs ~1.8L, leaving 3.2L buffer)
  - At 2% risk = Rs 10,000 per trade, can comfortably size 1 lot with stops
  - Can run 2 concurrent positions (2 x Rs 10K = Rs 20K total risk = 4% of capital)
- **Transaction cost impact on edge:**
  - With Rs 837 round-trip cost on NIFTY (65 lot), need ~13 points just to break even
  - For a strategy with 50-point average winner and 30-point average loser at 55% win rate: Edge = 0.55*50 - 0.45*30 = 14 points gross. After ~13 points costs, net edge = ~1 point. Costs destroy most of the edge
  - Must target larger moves (100+ points) or use strategies where cost is proportionally smaller

---

## Specific Position Sizing Formulas for Omega

### Takeaway
For the 1L->2L->4L->8L compounding strategy, use a hybrid approach: fixed fractional base (2-5% for small accounts), drawdown tiers, correlation adjustment, and a Kelly upper bound. The lot-size constraint is the binding constraint for accounts under 3L.

### Cited Findings
- Most traders stick to 1-2% risk per trade; going above 5% gets risky — [LuxAlgo](https://www.luxalgo.com/library/concept/optimal-f/)
- If one lot is too large for your risk budget, the instrument may be wrong for your account size — [Quantsapp](https://www.quantsapp.com/learn/articles/Six-rules-to-follow-if-you-are-an-Options-trader-with-small-capital-197)
- Margin buffer needed: avoid deploying 100% of capital as margin — [MotilaIOswal](https://www.motilaloswal.com/learning-centre/2025/7/position-sizing-how-much-capital-should-be-put-at-risk-per-trade)

### Inferences

**Omega Position Sizing Framework:**

```
INPUTS:
  account_equity = current account value
  base_risk_pct = 0.02 (2% for buying) or 0.015 (1.5% for selling)
  kelly_fraction = computed from backtest (use quarter-Kelly as cap)
  drawdown_pct = (peak_equity - current_equity) / peak_equity
  num_positions = count of open positions
  correlation = 0.85 (NIFTY-BANKNIFTY default)

STEP 1: Base risk amount
  risk_amount = account_equity * base_risk_pct

STEP 2: Drawdown adjustment
  if drawdown_pct < 0.05:
    dd_multiplier = 1.0
  elif drawdown_pct < 0.10:
    dd_multiplier = 0.75
  elif drawdown_pct < 0.15:
    dd_multiplier = 0.50
  elif drawdown_pct < 0.20:
    dd_multiplier = 0.25
  else:
    dd_multiplier = 0.0  # STOP TRADING

STEP 3: Correlation adjustment (if multiple positions)
  if num_positions > 1:
    corr_multiplier = 1 / sqrt(1 + correlation)
  else:
    corr_multiplier = 1.0

STEP 4: Kelly cap
  kelly_risk = account_equity * (kelly_fraction / 4)  # quarter-Kelly
  
STEP 5: Final risk per trade
  adjusted_risk = risk_amount * dd_multiplier * corr_multiplier
  final_risk = min(adjusted_risk, kelly_risk)

STEP 6: Position size (for option buying)
  max_premium_per_lot = stop_distance * lot_size
  num_lots = floor(final_risk / max_premium_per_lot)
  num_lots = max(num_lots, 0)  # Can't trade if risk budget < 1 lot cost

STEP 7: Margin check (for option selling)
  margin_per_lot = check_span_calculator()
  max_lots_by_margin = floor(account_equity * 0.60 / margin_per_lot)  # Keep 40% buffer
  num_lots = min(num_lots, max_lots_by_margin)
```

**Worked Examples:**

| Account | Risk% | Risk Rs | NIFTY Lot (65) @ 30pt stop | BANKNIFTY Lot (30) @ 100pt stop |
|---------|-------|---------|---------------------------|-------------------------------|
| 1,00,000 | 5%* | 5,000 | 2 lots (65*30=1,950/lot) | 1 lot (30*100=3,000/lot) |
| 1,00,000 | 2% | 2,000 | 1 lot | 0 lots |
| 2,00,000 | 2% | 4,000 | 2 lots | 1 lot |
| 5,00,000 | 2% | 10,000 | 5 lots | 3 lots |
| 5,00,000 | 1% | 5,000 | 2 lots | 1 lot |

*For 1L account, 5% may be necessary to trade at all, but this is high risk

**Doubling Strategy Math (1L -> 2L):**
- At 2% risk (Rs 2,000/trade) with 1 lot NIFTY:
  - Need Rs 1,00,000 profit to double
  - Average net profit per winning trade: ~50 points * 65 = Rs 3,250
  - Average net loss per losing trade: ~30 points * 65 = Rs 1,950
  - At 55% win rate: Expected value = 0.55*3250 - 0.45*1950 = Rs 910/trade
  - Trades to double: ~110 trades (ignoring compounding)
  - With compounding (growing size as account grows): ~85-90 trades
  - At 2 trades/day: ~45 trading days (~2 months)
- At 5% risk: roughly 2.5x faster but with much higher ruin probability

### Gaps
- No empirical data found on actual ruin probability for different position sizing methods on Indian index options
- Kelly edge estimation for options strategies is complex — no practical guide found for implementation with real Indian market data
- Fixed ratio delta parameter: no guidance found on optimal delta values for NIFTY/BANKNIFTY option trading
- No study found comparing position sizing methods specifically in the Indian derivatives context with real transaction costs
