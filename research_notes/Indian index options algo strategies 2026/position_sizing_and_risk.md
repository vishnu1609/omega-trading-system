# Position Sizing & Risk Management for Small-Account Indian Index Options

## Kelly Criterion for Options Trading with Limited History (<50 trades)

### Takeaway
Full Kelly is too aggressive for options (often implying 18-40% risk per trade); use quarter-Kelly or half-Kelly, and with <50 trades treat Kelly as a ceiling, not a target. Bayesian shrinkage or Monte Carlo simulation of edge estimates can partially compensate for small samples.

### Cited Findings
- Kelly formula for binary outcomes: f* = (bp - q) / b, where b = avg_win/avg_loss, p = win probability, q = 1-p — [AskRubyAI Blog](https://askrubyai.github.io/blog/posts/2026-02-17-kelly-criterion)
- For the user's metrics (54% win rate, avg win +572, avg loss -781): b = 572/781 = 0.732; f* = (0.732 x 0.54 - 0.46) / 0.732 = (0.395 - 0.46) / 0.732 = **-0.089 (negative)**. This means the system as measured does NOT have a positive Kelly fraction — the edge is not yet proven statistically — [Formula application]
- Partial-loss generalization (Rotando & Thorp): f* = p/a - (1-p)/b, where a = expected loss magnitude, b = expected win magnitude — [Wysocki 2025, arXiv:2508.16598](https://arxiv.org/html/2508.16598v1)
- One calculator applies "Bayesian shrinkage to account for parameter estimation error inherent in small sample sizes" — [TradingView Kelly Calculator](https://www.tradingview.com/script/83fHgI24-Kelly-Position-Size-Calculator/)
- Academic hybrid approach uses Monte Carlo simulation under GBM to estimate p, a, b from 252-day windows rather than raw trade counts — [Wysocki 2025](https://arxiv.org/html/2508.16598v1)
- Tastylive argues Kelly suits options because "probability and payoff can both be estimated before execution" — [Tastylive](https://www.tastylive.com/news-insights/kelly-criterion-explained-smarter-position-sizing-traders)

### Inferences
- **Critical finding**: With current metrics (54% WR, 572/781 W/L), the expectancy is NEGATIVE: (0.54 x 572) - (0.46 x 781) = 308.88 - 359.26 = -50.38 per trade. Kelly says don't bet at all until the edge is positive.
- With <50 trades, the confidence interval around win rate is extremely wide (54% +/- ~14% at 95% CI for n=50). The "true" win rate could easily be 40% or 68%.
- Until 100+ trades confirm a positive edge, use fixed-rupee risk sizing (1-2% of capital) rather than Kelly.
- If the edge improves (e.g., 58% WR with same W/L ratio): f* = (0.732 x 0.58 - 0.42) / 0.732 = 0.005/0.732 = 0.007 (0.7%). Even then, Kelly says risk <1% of capital.

### Gaps
- No source provided a validated Bayesian framework specifically for options with <50 trades that accounts for changing market regimes.

---

## Half-Kelly vs Quarter-Kelly for Fat-Tailed Options Returns

### Takeaway
Quarter-Kelly is the consensus recommendation for options trading, especially for small accounts. It trades ~25% of theoretical growth for dramatically lower drawdowns and ruin probability.

### Cited Findings
- Quarter-Kelly described as "a conservative approach with low volatility, recommended for risk-averse traders or those new to Kelly methodology" — [IntraAlpha](https://intraalpha.com/?p=49338)
- Half-Kelly called "a sweet spot" in Polymarket simulations — [AskRubyAI Blog](https://askrubyai.github.io/blog/posts/2026-02-17-kelly-criterion)
- Ralph Vince's optimal f at full strength implies "risking roughly 20% to 40% of the account per trade" — [NexusFi](https://nexusfi.com/a/risk-management/optimal-f-position-sizing)
- Vince himself presented Half-F (50% of optimal f) "as a practical compromise" — [TradingView Optimal F Script](https://jp.tradingview.com/script/b4HV7iJR-Optimal-F-by-Ralph-Vince-Position-Sizing-and-Risk-Analysis/)
- Worked example for Bank Nifty short strangle: Full Kelly = 18.3%, Half-Kelly = 9.15%, Quarter-Kelly = 4.6% of capital per trade — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- "Probability of hitting a given drawdown approaches certainty over the long run" (attributed to Vince's Portfolio Mathematics) — [BabyPips Forum](https://forums.babypips.com/t/the-most-profitable-trading-pattern-you-will-ever-encounter/70731?page=45)

### Inferences
- Options have fat tails on the loss side (can go to zero, gap risk). This makes the actual loss distribution worse than what a normal distribution assumes.
- Quarter-Kelly (or less) is appropriate because: (1) edge estimates are uncertain, (2) options losses are fat-tailed, (3) lot-size granularity prevents fine-tuning, (4) small accounts can't survive Kelly-sized drawdowns.
- For a 1L account trading 1 lot, the minimum position is already a large fraction of capital. Kelly becomes irrelevant when the minimum bet exceeds the Kelly fraction.

### Gaps
- No academic study directly compared half-Kelly vs quarter-Kelly specifically for Indian index options with fat-tailed return distributions.

---

## Anti-Martingale Position Sizing Implementation

### Takeaway
Anti-martingale (increase size after wins, decrease after losses) is equivalent to fixed-fractional sizing on current equity. The practical implementation is: risk a fixed % of current equity, which automatically scales up during winning streaks and down during losing streaks.

### Cited Findings
- "Halving size after a loss and doubling after a good trade" — [TradingView](https://il.tradingview.com/chart/EURUSD/ZThRRVna-Martingale-and-Anti-Martingale-Position-Size-Trading-Strategies)
- "Risking a fixed fraction of current equity automatically shrinks positions in drawdowns, which is why [LuxAlgo] calls this approach the practical default" — [LuxAlgo](https://www.luxalgo.com/library/concept/martingale-anti-martingale.md)
- "A single losing trade at peak position can wipe out accumulated gains from a winning streak" — [KuCoin Blog](https://www.kucoin.com/blog/Martingale-Strategy)
- Anti-martingale "performs best during sustained directional moves" — [KuCoin Blog](https://www.kucoin.com/blog/Martingale-Strategy)

### Specific Implementation for Omega Bot
```python
# Anti-martingale via fixed-fractional on current equity
def calculate_lots(current_equity, risk_pct, stop_loss_points, point_value, lot_size):
    """
    current_equity: account balance (not initial capital)
    risk_pct: e.g., 0.02 for 2%
    stop_loss_points: stop distance in index points
    point_value: rupee value per point per unit (e.g., 1 for options)
    lot_size: 75 for NIFTY, 30 for BANKNIFTY
    """
    risk_amount = current_equity * risk_pct
    risk_per_lot = stop_loss_points * point_value * lot_size
    lots = int(risk_amount / risk_per_lot)  # floor
    return max(lots, 0)  # never negative

# Example: 1L equity, 2% risk, 40pt stop, NIFTY
# risk = 2000, risk_per_lot = 40 * 1 * 75 = 3000 -> 0 lots (can't afford risk)
# With 50pt premium: risk_per_lot = 50 * 75 = 3750 -> 0 lots
# This shows 1L is VERY constrained for NIFTY
```

### Inferences
- For a 1L NIFTY account, anti-martingale sizing often yields 0 lots because the minimum risk per lot exceeds 2% of capital.
- Practical approach: use a fixed rupee risk (e.g., 2000) rather than a percentage, and accept that 1 lot is the only position size until capital grows.
- The "increase after wins" part only kicks in after meaningful capital growth (e.g., 1L -> 1.5L might still be 1 lot; need 2L+ to consider 2 lots).

### Gaps
- No source provided backtested anti-martingale results specifically for Indian index options.

---

## Risk Parity Across Multiple Concurrent Positions

### Takeaway
With 1-5L capital, avoid multiple concurrent positions entirely. At most, run one position at a time until capital exceeds 5L. If running directional + spread simultaneously, allocate by worst-case loss, not by number of positions.

### Cited Findings
- "Keep at least 40% of capital in reserve for VIX-driven margin increases and adjustments" (60% deployment cap) — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- For option selling: "allocate 2,50,000 per lot" covering margin + buffer + adjustment reserve — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- "Size from the loss you can accept, not from the margin you have available" — [OneTradeJournal](https://onetradejournal.com/glossary/position-sizing)

### Inferences
- At 1L: only 1 directional option buy at a time. No spreads (insufficient margin).
- At 2.5L: 1 lot selling (spread) OR 1-2 lots buying. Not both simultaneously.
- At 5L: 2 lots selling OR 3 lots buying. Can consider 1 spread + 1 directional if risk per trade is halved.
- Correlation: NIFTY and BANKNIFTY are ~0.85 correlated. Treat simultaneous NIFTY + BANKNIFTY positions as essentially the same risk. Never run both.

### Gaps
- No source provided a formal risk-parity framework tailored to Indian index options with lot-size constraints.

---

## Sizing Directional Trades vs Credit Spreads

### Takeaway
Size directional option buys by premium at risk (can lose 100%). Size credit spreads by max loss (spread width x lot size). Different instruments, different sizing logic.

### Cited Findings
- For option buying: "Full premium is at risk if the option expires worthless, so size on the premium paid" — [OneTradeJournal](https://onetradejournal.com/glossary/position-sizing)
- For option selling: "allocate 2,50,000 per lot" (margin 1,10,000 + buffer 80,000 + adjustment 60,000) — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- "Do not use Kelly Criterion as a direct position sizing tool for Nifty/BankNifty F&O" — [OptionX](https://optionx.trade/blogs/position-sizing-options-trading-gap-risk)
- Fixed rupee risk formula: Lots = Max_Rupee_Risk / (Stop_Loss_Points x Lot_Size) — [OptionX](https://optionx.trade/blogs/position-sizing-options-trading-gap-risk)

### Sizing Rules Table

| Trade Type | Capital 1L | Capital 2.5L | Capital 5L |
|---|---|---|---|
| Directional buy (NIFTY 75) | 1 lot, max premium 2000 | 1 lot, max premium 5000 | 1-2 lots, max premium 10000 |
| Directional buy (BANKNIFTY 30) | 1 lot, max premium 2000 | 1 lot, max premium 5000 | 1-2 lots, max premium 10000 |
| Credit spread (NIFTY) | NOT POSSIBLE | 1 lot (if margin allows) | 1-2 lots |
| Credit spread (BANKNIFTY) | NOT POSSIBLE | 1 lot (if margin allows) | 1-2 lots |

### Inferences
- At 1L capital, only directional option buying is feasible. Spreads require margin that exceeds the account.
- Max premium for a 1L account: 2% = 2000. NIFTY ATM options often cost 150-300 per unit x 75 = 11,250-22,500 per lot. This means you can only afford deep OTM options or very near-expiry options.
- BANKNIFTY is more accessible: 150 x 30 = 4,500 per lot. More affordable but still represents 4.5% of 1L capital.

---

## Optimal Capital Fraction Per Trade (1L Account)

### Takeaway
For a 1L account: risk 1-2% (1000-2000) per trade. The binding constraint is lot size, not percentage — you will almost always trade exactly 1 lot or skip the trade entirely.

### Cited Findings
- "With 1,00,000 capital: Max Lots (Selling) = 0, Max Lots (Buying) = 1, Max Risk/Trade = 2,000" — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- "With 2,50,000: Max Lots (Selling) = 1, Max Lots (Buying) = 2, Max Risk/Trade = 5,000" — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- Scale up: "Add 1 lot for every 2,50,000 increase in account value from trading profits (not deposits)" — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- "Scale up only after 2+ consecutive profitable weeks. Never increase size to recover losses." — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)
- Lot sizes: NIFTY = 75 (some sources say 65, verify on NSE), BANKNIFTY = 30 — [OneTradeJournal](https://onetradejournal.com/glossary/position-sizing); [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-position-sizing)

### Practical Reality for 1L Account
```
NIFTY (lot=75):
  ATM option ~200/unit -> 200 x 75 = 15,000 per lot (15% of capital!)
  2% risk = 2,000 -> need stop at 2000/75 = 26.7 points
  
BANKNIFTY (lot=30):
  ATM option ~300/unit -> 300 x 30 = 9,000 per lot (9% of capital)
  2% risk = 2,000 -> need stop at 2000/30 = 66.7 points

Conclusion: BANKNIFTY is more practical for 1L accounts
  - Lower lot cost as % of capital
  - Wider stop-loss possible within 2% risk budget
```

### Inferences
- A 1L account is structurally constrained. The minimum position (1 lot) often exceeds prudent risk limits.
- Focus on BANKNIFTY option buying: lower absolute cost per lot, more room for stop-losses.
- Accept that each trade risks 5-15% of capital (1 lot premium). This means you MUST have a high win rate or favorable R:R to survive.
- The 1L->2L doubling is the hardest step. Consider: start with 2-3L if possible to avoid the structural disadvantage.

---

## Dynamic Position Sizing Based on Win Rate and Drawdown

### Takeaway
Use a two-factor dynamic sizing model: (1) reduce size proportionally to drawdown depth, and (2) use a rolling win-rate multiplier. This is the most practical approach for a small-account algo bot.

### Cited Findings
- Tiered protocol: "Stop trading at 5%+ drawdown, re-enter at 25% size, graduate 25% -> 50% -> 75% -> 100%" — [Tradezella](https://www.tradezella.com/blog/drawdown-management)
- "Cut risk by 50% after 3 consecutive losses, return to full size once account returns to breakeven" — [VulcanPost](https://vulcanpost.com/914008/pro-traders-cut-their-position-size-after-a-losing-streak-while-beginners-do-the-exact-opposite/)
- "Determine whether losses are variance or behavioral before adjusting" — [VulcanPost](https://vulcanpost.com/914008/pro-traders-cut-their-position-size-after-a-losing-streak-while-beginners-do-the-exact-opposite/)
- MQL5 dynamic sizing: uses drawdown-based multiplier on position size — [MQL5](https://www.mql5.com/en/blogs/post/766052)

### Proposed Implementation
```python
def dynamic_position_multiplier(
    current_equity, peak_equity, 
    recent_wins, recent_total,  # last N trades
    consecutive_losses
):
    """Returns a multiplier 0.0 - 1.0 to apply to base position size"""
    
    # Factor 1: Drawdown-based scaling
    drawdown_pct = (peak_equity - current_equity) / peak_equity
    if drawdown_pct >= 0.15:
        dd_mult = 0.0  # STOP TRADING
    elif drawdown_pct >= 0.10:
        dd_mult = 0.25
    elif drawdown_pct >= 0.05:
        dd_mult = 0.50
    else:
        dd_mult = 1.0
    
    # Factor 2: Rolling win rate (last 20 trades)
    if recent_total >= 10:
        rolling_wr = recent_wins / recent_total
        if rolling_wr < 0.40:
            wr_mult = 0.50
        elif rolling_wr < 0.50:
            wr_mult = 0.75
        else:
            wr_mult = 1.0
    else:
        wr_mult = 0.75  # insufficient data, be conservative
    
    # Factor 3: Consecutive loss breaker
    if consecutive_losses >= 5:
        streak_mult = 0.0  # STOP
    elif consecutive_losses >= 3:
        streak_mult = 0.50
    else:
        streak_mult = 1.0
    
    return min(dd_mult, wr_mult, streak_mult)
```

### Inferences
- Use the minimum of all three multipliers (most conservative signal wins).
- For a 1L account where position is always 1 lot, the multiplier maps to: 1.0 = trade, <1.0 = skip (can't do fractional lots).
- The drawdown multiplier is the most important factor for account survival.

---

## Maximum Drawdown Limits and Pause Rules

### Takeaway
Set a hard 15% max drawdown limit (15,000 on 1L). At that level, stop all trading for minimum 3-5 trading days. Resume at 25% position size and graduate back up over 2+ weeks of profitable trading.

### Cited Findings
- "Stop, reset and come back the next day" after daily limit hit — [TradeZero](https://tradezero.com/blog/the-drawdown-circuit-breaker-building-a-quantitative-trading-halt-plan)
- Daily loss limit formula: Risk_per_trade x max_full_losses_per_day. Example: 2% x 4 = 8% daily max — [TradeZero](https://tradezero.com/blog/the-drawdown-circuit-breaker-building-a-quantitative-trading-halt-plan)
- After 4 losses at 2% each, account retains 0.98^4 = 92.24% (7.76% drawdown) — [TradeZero](https://tradezero.com/blog/the-drawdown-circuit-breaker-building-a-quantitative-trading-halt-plan)
- A 10% drawdown needs 11.1% gain to recover; 20% needs 25%; 50% needs 100% — [Tradezella](https://www.tradezella.com/blog/drawdown-management)
- "Do not retool a profitable system during a losing streak. Review it during a winning streak instead." — [TradeZero](https://tradezero.com/blog/the-drawdown-circuit-breaker-building-a-quantitative-trading-halt-plan)

### Recommended Circuit Breaker Design for Omega Bot
```
DAILY LIMITS:
  - Max loss per trade: 2% of current equity (or 2,000 for 1L)
  - Max trades per day: 3
  - Daily loss limit: 5% of equity or 3 losing trades, whichever comes first
  - Action: Stop trading for the day

CONSECUTIVE LOSS LIMITS:
  - 3 consecutive losses: Reduce to 50% size (for 1L = skip next trade)
  - 5 consecutive losses: Stop trading for 2 days
  - Action: Review trade logs, check if strategy assumptions still hold

DRAWDOWN LIMITS:
  - 5% drawdown: Reduce position size by 50%
  - 10% drawdown: Reduce to 25% size, review strategy
  - 15% drawdown: STOP ALL TRADING for 5 days minimum
  - 20% drawdown: STOP TRADING, full strategy review required
  
RECOVERY PROTOCOL:
  - After pause: Resume at 25% of normal size
  - After 3 consecutive winners: Move to 50%
  - After account recovers to -5% from peak: Move to 75%
  - After account recovers to breakeven: Resume 100%
  - NEVER increase size to recover losses faster
```

### Inferences
- The recovery math strongly favors preventing deep drawdowns over recovering from them.
- For a 1L account, 15% drawdown = 15,000. At that point, capital is 85,000 and the account may no longer meet margin requirements for some trades.
- The pause duration should be at least 3 days to break emotional patterns, but not so long that market opportunities are missed.

---

## VIX-Based Position Scaling

### Takeaway
Scale position size inversely with India VIX percentile rank. The academic hybrid (Kelly x VIX-scaling) outperformed pure Kelly or pure VIX-based sizing in drawdown control.

### Cited Findings
- Hybrid formula: Q_t = floor((PV_t / M) x f* x (1 - P_rank(VIX_t, W))) — [Wysocki 2025, arXiv:2508.16598](https://arxiv.org/html/2508.16598v1)
- P_rank = percentile rank of current VIX over lookback window W (21-252 days). Higher VIX = smaller position. — [Wysocki 2025](https://arxiv.org/html/2508.16598v1)
- Hybrid drawdowns "generally contained below 11%" — [Wysocki 2025](https://arxiv.org/html/2508.16598v1)
- Practitioner India VIX thresholds: "Full size when India VIX < 13, ~75% size between 13-17, 50% or less above 17" — [TradingView](https://www.tradingview.com/chart/NIFTY/tVtKiBKA-How-to-Use-India-VIX-to-Size-Your-Positions)
- One author claims VIX regime filtering "cut drawdown by 41%" though this is unverified — [DEV Community](https://dev.to/shaktitiwari/india-vix-mastery-how-to-use-fear-as-a-trading-signal-4ghk)
- Best out-of-sample hybrid: 5 DTE, 0% OTM, VIX30D 63-day memory, GK 3-day vol: 23.13% return, 9.46% max DD — [Wysocki 2025](https://arxiv.org/html/2508.16598v1)

### Proposed India VIX Scaling for Omega Bot
```python
def vix_position_multiplier(current_vix, vix_history_63d):
    """
    Returns multiplier 0.0-1.0 based on India VIX percentile
    Uses 63-day lookback (academic optimal for hybrid)
    """
    percentile = sum(1 for v in vix_history_63d if v < current_vix) / len(vix_history_63d)
    
    # Simple version (practitioner thresholds)
    if current_vix < 13:
        return 1.0   # Low vol: full size
    elif current_vix < 17:
        return 0.75   # Normal vol: 75%
    elif current_vix < 22:
        return 0.50   # Elevated vol: 50%
    else:
        return 0.25   # High vol: 25% or skip
    
    # Academic version (continuous scaling)
    # return max(0.1, 1.0 - percentile)
```

### Inferences
- The continuous percentile approach is theoretically cleaner than discrete thresholds.
- For a 1L account with 1-lot positions, VIX scaling becomes binary (trade or don't trade) since you can't do fractional lots.
- India VIX above 20 historically correlates with large intraday swings — position reduction or skipping trades is prudent.
- VIX scaling is MORE important for option sellers than buyers. Buyers benefit from high vol (cheaper puts/calls relative to movement).

---

## Time-of-Day Risk Adjustments

### Takeaway
No rigorous source was found on time-of-day position sizing for Indian index options. Practitioner consensus is to avoid new positions in the last 30 minutes and reduce size near expiry-day close.

### Cited Findings
- "Reduce lot size on expiry day, because weekly options decay faster and can move sharply" — [OneTradeJournal](https://onetradejournal.com/glossary/position-sizing)
- Gap risk is highest for overnight positions; intraday positions don't face gap risk — [OptionX](https://optionx.trade/blogs/position-sizing-options-trading-gap-risk)

### Inferences
- **Opening 30 minutes (9:15-9:45)**: Wide bid-ask spreads, high volatility. Consider reduced size or waiting for price discovery.
- **Core hours (10:00-14:30)**: Normal sizing. Best liquidity.
- **Last hour (14:30-15:30)**: Theta decay accelerates. For option buyers, avoid opening new positions unless strong conviction. For option sellers, this is favorable.
- **Expiry day**: Gamma risk is extreme. Reduce position size by 50% or avoid entirely for small accounts.

### Gaps
- No academic or backtested study on optimal time-of-day sizing for Indian index options was found.

---

## Recovery from Drawdown: Optimal Re-Entry

### Takeaway
After a drawdown, the optimal approach is graduated re-entry: start at 25% size, scale up over 2-3 weeks of profitable trading. Never try to recover losses by increasing size.

### Cited Findings
- Tiered recovery: "Re-enter at 25% size, graduate 25% -> 50% -> 75% -> 100%" — [Tradezella](https://www.tradezella.com/blog/drawdown-management)
- "Cut risk by 50% after 3 consecutive losses" — [VulcanPost](https://vulcanpost.com/914008/pro-traders-cut-their-position-size-after-a-losing-streak-while-beginners-do-the-exact-opposite/)
- "Size from the worst realistic streak, not the average trade" — [FXStreet](https://www.fxstreet.com/education/position-sizing-after-a-loss-why-the-buffer-matters-more-than-the-stop-202609210543)
- "Don't retool during a losing streak" — [TradeZero](https://tradezero.com/blog/the-drawdown-circuit-breaker-building-a-quantitative-trading-halt-plan)
- Sources disagree on whether cutting size after losses is always optimal vs a form of "emotional relief" — [Multiple forum sources]

### Recovery Protocol for Omega Bot
```
After STOP triggered (10%+ drawdown):
  1. Minimum 3-day pause (5 days if 15%+ drawdown)
  2. During pause: Review all trades, check strategy assumptions
  3. Resume at 25% position sizing (for 1L = only take highest-conviction trades)
  4. Graduation criteria:
     - 3 consecutive winners -> move to 50%
     - Win rate > 55% over next 10 trades -> move to 75%
     - Account within 5% of previous peak -> move to 100%
  5. If another 5% drawdown occurs during recovery -> restart protocol
```

### Inferences
- The graduated approach is psychologically and mathematically sound. It prevents revenge trading.
- For a 1-lot account, "25% size" means being much more selective about which trades to take, not literally trading a quarter lot.
- The diagnosis step (variance vs behavioral error) is crucial. If the losses are from strategy drift, the fix is discipline, not sizing.

---

## Compounding Goal Reality Check (1L -> 2L -> 4L -> 8L)

### Takeaway
The 1L->2L doubling is the hardest and most dangerous phase. With current negative expectancy, compounding is not possible. Fix the edge first.

### Key Calculations
```
Current metrics: 54% WR, avg win +572, avg loss -781
Expectancy per trade: (0.54 x 572) - (0.46 x 781) = -50.38 (NEGATIVE)
Expected result over 100 trades: -5,038 loss

Required for doubling (1L -> 2L):
  At 1 trade/day, ~250 trading days/year
  Need +1,00,000 in profits
  
  If expectancy improves to +200/trade:
    500 trades to double = ~2 years
    
  If expectancy improves to +500/trade:
    200 trades to double = ~10 months
    
  Required edge: Either improve win rate to 60%+ OR 
  improve avg winner to 1000+ (keeping avg loss at 781)
```

### Path Forward
1. **Paper trade until expectancy is provably positive** (100+ trades, positive expectancy with 95% confidence)
2. **Start live at 1L with strict 15% max drawdown** (stop at 85K)
3. **1L -> 2L**: 1 lot BANKNIFTY, 2% risk, ~6-18 months if edge is real
4. **2L -> 4L**: Can add lot on some trades, still conservative
5. **4L -> 8L**: 2 lots max, can run occasional spreads
6. **8L+**: Proper position sizing becomes possible, Kelly-based

### Critical Risk
- Risk of ruin for a 1L account with negative expectancy approaches 100% over time
- Even with positive expectancy, a 1L account trading 1 lot of NIFTY (15% of capital per trade) has high ruin probability
- **Priority #1: Prove the edge exists. Everything else is secondary.**
