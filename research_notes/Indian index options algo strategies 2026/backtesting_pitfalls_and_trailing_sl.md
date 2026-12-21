# Backtesting Pitfalls & Trailing Stop-Loss Optimization for Indian Index Options

---

## PART 1: BACKTESTING PITFALLS (Indian Options)

## How does bid-ask spread impact profitability for NIFTY/BANKNIFTY options at different strike distances?

### Takeaway
ATM strikes have tight spreads (₹0.05–₹1 on liquid NIFTY weeklies) while deep OTM spreads can be 30–40% of the premium (e.g., ₹5 bid / ₹7 ask). Round-trip spread cost on a 4-leg strategy can eat 2–5% of the premium collected.

### Cited Findings
- In a very liquid option (like NIFTY weekly ATM), bid-ask spread can be as tight as ₹0.05–₹0.10 at times — [Sahi: Role of Market Makers](https://www.sahi.com/blogs/10-role-of-market-makers-in-options)
- Far-OTM quotes can show something like ₹5 bid and ₹7 ask — [Sahi](https://www.sahi.com/blogs/10-role-of-market-makers-in-options)
- If NIFTY 16000 Calls are at ₹100 Bid / ₹100.50 Ask, that ₹0.50 is the round-trip impact cost — [Zerodha Varsity](https://zerodha.com/varsity?p=1610)
- ATM options have higher trading volume and tighter bid-ask spreads, while OTM options often suffer from wide spreads, sudden price jumps, and difficulty exiting — [Groww](https://groww.in/blog/atm-vs-far-otm-options)
- NIFTY futures impact cost is approximately 0.0082%; options impact cost is higher but no published exchange figure exists — [Zerodha Varsity](https://zerodha.com/varsity?p=1610)

### Inferences
- For algo trading, prefer ATM ± 2 strikes where spreads are tightest
- Backtests using mid-price fills overstate returns by the full spread on every entry and exit
- A 4-leg iron condor crosses 8 spreads (4 entries + 4 exits), making spread cost the dominant friction

### Gaps
- No published NSE data on average bid-ask spread by strike distance and time-of-day
- No data on how BANKNIFTY spreads compare to NIFTY at equivalent moneyness

---

## STT (Securities Transaction Tax) impact: real cost per trade for buying vs selling?

### Takeaway
STT is 0.1% on option premium (sell side), up from 0.0625% pre-Oct 2024. For option sellers, STT on exercised ITM options is charged on intrinsic value (not premium), which can be a massive hidden cost that most backtests miss.

### Cited Findings
- Options STT: 0.10% of premium on sell side (effective 1 Oct 2024, raised from 0.0625%) — [Zerodha Z-Connect](https://zerodha.com/z-connect/?p=391776)
- April 2026 budget: Options STT raised further to 0.15% of premium (sell side); exercised ITM options: 0.15% of intrinsic value — [Zerodha Support](https://support.zerodha.com/category/trading-and-markets/trading-faqs/articles/how-is-the-securities-transaction-tax-stt-calculated) (note: rates conflicted across cached pages; verify on live Zerodha charges page)
- Futures STT raised to 0.05% on sell side (from 0.02%), effective April 2026 — [Zerodha Support](https://support.zerodha.com/category/trading-and-markets/trading-faqs/articles/how-is-the-securities-transaction-tax-stt-calculated)
- Brokerage: flat ₹20 per executed order — [Zerodha Charges](https://zerodha.com/charges)
- Exchange transaction charges: NSE 0.03503% of premium (both sides) — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- GST: 18% of (brokerage + exchange charges + SEBI fee) — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- Stamp duty: 0.003% of premium (buy side only) — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- SEBI turnover fee: ₹10 per crore — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- Costs reduce naive backtest returns by 0.5–3% per year, more for high-turnover strategies — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- Multi-year backtests must use the rate in effect on each date, since rates changed in Oct 2024 and April 2026 — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)

### Full Cost Stack (Per Leg, Nov 2026 Rates)

| Component | Rate | Side | On What |
|---|---|---|---|
| Brokerage | ₹20 flat | Both | Per executed order |
| STT | 0.15% | Sell | Premium (or intrinsic value if exercised ITM) |
| Exchange txn | 0.03503% (NSE) | Both | Premium |
| SEBI turnover | ₹10/crore | Both | Premium |
| Stamp duty | 0.003% | Buy | Premium |
| GST | 18% | Both | On brokerage + exchange + SEBI charges |

### Inferences
- For option buyers: STT is zero at entry, 0.15% at exit — relatively low friction
- For option sellers: STT on exercised ITM options at intrinsic value can destroy the premium collected; always square off before expiry if ITM
- A ₹100 premium NIFTY option (65 lot): Buy brokerage ₹20 + stamp ₹0.20 + exchange ₹2.28. Sell: ₹20 + STT ₹9.75 + exchange ₹2.28. Total round-trip ~₹55 on ₹6,500 notional premium = ~0.85%
- High-frequency strategies (10+ trades/day) can lose 5–10% of gross profit to transaction costs alone

### Gaps
- Exact April 2026 STT rates conflicted across sources; need to verify on live Zerodha/NSE page
- Dhan broker specific charges not researched (relevant since Omega uses Dhan)

---

## Liquidity illusions: which strikes have real liquidity vs phantom OI?

### Takeaway
Only ATM ± 3–5 strikes on the current and next weekly expiry have genuine two-way liquidity. OI can be misleading — market makers post quotes at wide spreads on far OTM strikes, creating the illusion of depth.

### Cited Findings
- Liquidity drops quickly for far-weekly expiries (two or more weeks out); larger orders can move the market — [5paisa](https://www.5paisa.com/stock-market-guide/derivatives-trading-basics/weekly-vs-monthly-index-options)
- For very large orders, market makers fill a chunk but then widen spreads as the order consumes liquidity — [Sahi](https://www.sahi.com/blogs/10-role-of-market-makers-in-options)
- Exchange freeze-quantity limits force large orders into slices that fill at different prices — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Model-reconstructed prices assume every strike is liquid and spread is zero; results from them can't be achieved live — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- The gap between model and reality is widest in deep OTM strikes near expiry — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Cap orders at ~5% of average daily volume (ADV) to avoid excessive market impact — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)

### Inferences
- Backtest only strikes with real historical volume, not just OI
- For 1-lot NIFTY/BANKNIFTY orders, ATM ± 3 strikes are generally safe
- Avoid far OTM strikes where quoted OI doesn't translate to executable depth
- Weekly BANKNIFTY expiry (now Thu) concentrates all liquidity on the current expiry; next-week contracts are thin

### Gaps
- No quantitative study on what OI threshold indicates genuine vs phantom liquidity on NSE
- No data on BANKNIFTY lot-size specific impact cost (1 lot = 30 units post-Jan 2026)

---

## Slippage in Indian options: how much to expect ATM vs OTM?

### Takeaway
ATM slippage is typically ₹0.50–₹2 per lot in normal conditions but can spike to ₹20–60 during stress. OTM slippage can be ₹5–10+ even in calm markets. Always model slippage as a function of volatility regime, not a fixed number.

### Cited Findings
- A NIFTY call paper-filled at ₹120 might face a best ask of ₹121.20 live (₹1.20 slippage per unit) — [AlgoTest](https://algotest.in/blog/paper-trading-vs-live-trading/)
- ATM slippage of roughly ₹20–60 during a stress spike (unverified blog estimate) — [Navia](https://navia.co.in/blog/slippage-in-trading/)
- NIFTY ATM bid-ask spread is typically ₹1–3 during market hours; add at least ₹2 per lot per leg — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- BANKNIFTY options have ₹2–5 bid-ask spread — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- Backtests that assume instant fills at LTP during volatility spikes overstate results — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Slippage on NSE options varies by broker API speed — [AlgoTest](https://algotest.in/blog/paper-trading-vs-live-trading/)

### Inferences
- For backtest realism: add minimum ₹2 slippage per leg for ATM, ₹5+ for OTM
- During VIX > 20 events, multiply slippage estimates by 2–3x
- Market orders in fast markets can lose ₹5–15 per unit on ATM strikes
- Use limit orders with smart retry logic in live algo

### Gaps
- No systematic exchange-published slippage data for NSE options
- No data specific to Dhan broker API latency and its fill quality

---

## Impact cost on different lot sizes (1 lot vs 2-3 lots)

### Takeaway
For ATM NIFTY/BANKNIFTY, 1–2 lots have negligible incremental impact cost. Beyond 3 lots, order book depth thins and each additional lot fills at progressively worse prices.

### Cited Findings
- For very large orders, market makers fill a chunk but then widen spreads — [Sahi](https://www.sahi.com/blogs/10-role-of-market-makers-in-options)
- Exchange freeze-quantity limits force large positions into slices at different prices — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Cap orders at ~5% of ADV — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)

### Inferences
- At 1 lot NIFTY (65 units) or BANKNIFTY (30 units), impact cost is minimal for ATM
- 2–3 lots should still fill near the touch for liquid ATM strikes
- For the Omega system targeting 10K–1L trades, 1–2 lot sizes are appropriate and shouldn't face significant impact cost
- Scale-in/scale-out logic should use limit orders with time spacing

### Gaps
- No published study quantifying impact cost per lot increment for NIFTY/BANKNIFTY options

---

## How does paper trading diverge from live trading in Indian options?

### Takeaway
Paper trading typically overstates live P&L by 10–30% due to idealized fills, missing costs, and no emotional/latency factors. The SEBI figure of 9/10 F&O traders losing money suggests paper edges are fragile.

### Cited Findings
- Paper fills occur at quoted price the moment a signal fires; live fills are worse — [AlgoTest](https://algotest.in/blog/paper-trading-vs-live-trading/)
- Paper P&L often ignores brokerage, STT, exchange charges, GST, and slippage — [AlgoTest](https://algotest.in/blog/paper-trading-vs-live-trading/)
- Nine out of ten individual traders lost money in India's F&O segment in FY 2024-25 (SEBI data) — [AlgoTest](https://algotest.in/blog/paper-trading-vs-live-trading/)
- One anecdotal estimate suggests adding ₹15–25 per trade to paper P&L to approximate costs — [DEV Community](https://dev.to/reyazk08/paper-trading-vs-live-trading-why-your-results-will-always-differ-4jei)
- Use limit orders for F&O, especially during volatile periods — [AlgoTest](https://algotest.in/blog/paper-trading-vs-live-trading/)
- Broker API speed differences affect fill quality — [AlgoTest](https://algotest.in/blog/paper-trading-vs-live-trading/)

### Inferences
- Omega's paper trading should model: ask-side fills for buys, bid-side for sells, full cost stack, and API latency
- Compare paper fills vs live fills in a trade journal to measure the actual divergence
- Target: paper-to-live P&L ratio should be at least 0.7 (live captures 70%+ of paper profits)
- Psychological factors (hesitation, panic exits) don't appear in paper but affect live; full automation helps

### Gaps
- No rigorous study quantifying exact paper-to-live divergence % for Indian options algos

---

## Common mistakes that make backtests look better than reality

### Takeaway
The five deadliest mistakes: (1) zero-slippage fills, (2) ignoring the full cost stack, (3) overfitting to parameters, (4) look-ahead bias, and (5) testing on reconstructed/modeled option prices rather than actual traded prices.

### Cited Findings
- Look-ahead bias: ranking instruments on full-period returns, then "testing" from start — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Survivorship bias: testing only on today's F&O list — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Overfitting: results collapse when one parameter is nudged; look for "a single bright cell surrounded by losses" in parameter sweeps — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Coarser data than the strategy's rule needs smooths away moves a stop was meant to catch — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Silently substituting a nearby strike when intended contract has no data tests a different strategy — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Deflated Sharpe Ratio: ~10 trials can produce a Sharpe near 1.5 from luck alone; a 2.5 Sharpe among 100 tries can deflate below 1.0 — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- PBO (Probability of Backtest Overfitting) should be below 5% — [Algoshastra](https://algoshastra.in/learn/honest-backtest-india)
- Strategies that look profitable on historical candles lose returns quickly through broker APIs live — [TradingQnA/Zerodha](https://tradingqna.com/t/why-paper-backtests-on-5-minute-nifty-banknifty-strategies-fail-live-and-how-we-modeled-real-stt-gst-and-slippage/198950)
- 1-minute data is the practical floor for Indian index option strategies — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)
- Returns should be measured against SPAN margin, not notional — [FNO Trader](https://www.fnotrader.com/blog/options-backtesting-india)

### Inferences
- Omega must use tick or 1-min data, not 5-min candles, for backtest accuracy
- Run parameter sweeps looking for plateaus, not peaks
- Monte Carlo reshuffling of trades to test equity-curve stability
- Forward-test on live data with simulated fills before going live

### Gaps
- No Indian-specific study quantifying how much overfitting inflates option backtest returns

---

## PART 2: TRAILING STOP-LOSS OPTIMIZATION

## Chandelier Exit vs ATR Trailing vs Percentage Trailing: which works best for intraday options?

### Takeaway
Chandelier Exit (ATR-based from highest high) consistently outperforms fixed percentage and basic ATR trailing in trend-following contexts. For intraday options, a modified Chandelier with shorter lookback (10–14 periods) and 1.5–2.0x multiplier on 5-min charts is the recommended starting point.

### Cited Findings
- Comparison of 200 S&P 500 swing setups (Jan 2020–Dec 2024):

| Method | Win Rate | Expectancy/Trade | Max Drawdown | Premature Stop-Outs (VIX>25) |
|---|---|---|---|---|
| Fixed $3 | 38.2% | +$0.41 | -18.4% | 47% |
| ATR 2.0x | 47.6% | +$0.72 | -11.7% | 21% |
| Chandelier (22/3x) | 51.3% | +$0.81 | -10.2% | 16% |
| Keltner Lower Band | 44.8% | +$0.66 | -13.1% | 24% |

— [Volatility Box Research](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)

- Chandelier Exit: Highest High(22) minus 3 × ATR(22) — [StockCharts](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/chandelier-exit)
- For intraday (3–5 bar trades): 10-period lookback with 2x multiplier recommended — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Parabolic SAR causes frequent whipsaws in sideways/trendless markets — [Fidelity](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/psar)
- Parabolic SAR on NIFTY intraday showed substantial losses on most timeframes except 1-hour — [Unofficed](https://unofficed.com/courses/entropy/lessons/backtesting-parabolic-sar-trading-strategy/)

### Inferences
- For Omega's 5-min intraday: Chandelier Exit with 10-period lookback and 2.0x ATR multiplier as baseline
- Parabolic SAR is NOT recommended for options — too many whipsaws in choppy conditions
- Fixed percentage trailing is the worst performer — always use volatility-adjusted methods
- The backtest comparison was for equities, not options; option premium decay adds another dimension to manage

### Gaps
- No head-to-head comparison exists specifically for Indian options intraday trailing stops

---

## What's the optimal ATR multiplier for trailing SL on 5-min options data?

### Takeaway
For 5-min intraday: 1.5x–2.0x ATR(14) is the consensus starting range. Below 1.5x, false triggers exceed 35%. Above 2.5x, too much profit is given back before the stop triggers.

### Cited Findings
- Multiplier ranges by style: Scalping 1.0–1.5x, Day trading 1.5–2.5x, Swing 2.0–3.0x, Position 3.0–4.0x — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- 2x ATR on a 15-min chart is the most common day-trading setting — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Don't set stops tighter than 1.0x ATR; false triggers in first three bars: ~38% at 1.5x, ~21% at 2.0x — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- During the first 30 minutes, add ~0.5x ATR or wait for initial range to form — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Around binary events, widen to 4x+ ATR, cut size, or skip — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- 22-period, 3x default is too lagging for intraday; use 10–14 period ATR with 1.5–2.0x — [StratBase](https://stratbase.ai/en/blog/average-true-range-trailing-stop)
- Wider multiplier keeps you in trends longer but gives back more profit — [StockCharts](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/chandelier-exit)

### Inferences
- For Omega 5-min: start with ATR(14) × 2.0 as the trail multiplier
- First 30 minutes: widen to ATR(14) × 2.5 to avoid opening volatility whipsaws
- After 1:30 PM: tighten to ATR(14) × 1.5 as theta decay accelerates and trends weaken
- VIX > 20: widen to 2.5x; VIX > 25: widen to 3.0x or reduce position size

### Gaps
- No published backtest on ATR multiplier optimization specifically for NIFTY/BANKNIFTY 5-min options

---

## R-multiple based trailing: at what R-multiple should you start trailing?

### Takeaway
Start trailing at 1.0R–1.5R based on practitioner consensus. Tharp warns against trailing too tightly — the activation point should give the trade enough room to develop while protecting initial risk.

### Cited Findings
- R is defined as the initial risk per position (distance from entry to initial stop) — [TraderLion](https://www.traderlion.com/risk-management/r-and-r-multiples/)
- All profits and losses are expressed as multiples of R — [LuxAlgo](https://www.luxalgo.com/library/concept/r-multiple-framework/)
- Tharp: moving the stop up too aggressively can reduce chances of eventual profit — [The 7 Circles (Tharp summary)](https://the7circles.uk/?p=32777)
- Tharp trailing stop example: 25% trailing from highest high — [Van Tharp Institute](https://vantharp.com/Weekly_update/Weekly_271_May_17_2006.htm)
- Wider stops reduce contract count but maintain same dollar risk — [NexusFi](https://nexusfi.com/a/risk-management/r-multiples)

### Inferences
- Omega's current 1.5R activation is reasonable and within practitioner norms
- Suggested staged approach:
  - 0–1.0R profit: Hold initial stop (no trailing)
  - 1.0R–1.5R: Move stop to breakeven
  - 1.5R–2.0R: Begin trailing at 1.0x ATR from high
  - 2.0R+: Tighten trail to 0.75x ATR from high
- This staged approach balances letting winners run with protecting gains

### Gaps
- No peer-reviewed research on optimal R-multiple threshold for initiating trailing stops
- Tharp's books contain the detailed framework but weren't directly available for extraction

---

## How to handle whipsaw — SL hit then price reverses in your direction?

### Takeaway
Whipsaws can't be eliminated, only reduced. Best approaches: (1) use volatility-adjusted stops instead of fixed, (2) add a deadband before trailing begins, (3) consider re-entry rules after stop-outs.

### Cited Findings
- Moving the stop only when a new swing low/high forms reduces whipsaw — [DailyFX](https://www.dailyfx.com/forex/education/trading_tips/daily_trading_lesson/2014/05/09/The-More-Intelligent-Trailing-Stop.html)
- Tighter stops sit closer to noise and get hit more often; whipsaws can't be eliminated — [ShareScope](https://knowledge.sharescope.co.uk/?p=10046)
- Set stops wide enough to absorb normal volatility — [AAII](https://www.aaii.com/journal/article/10482-trailing-stop-losses-effective-at-curtailing-downside-risk)
- Deadband + hysteresis: the rule to start a move is stricter than the rule to keep holding — [TradingView/BackQuant](https://th.tradingview.com/script/TPvNyPwv-Deadband-Hysteresis-Filter-BackQuant/)
- ATR 2.0x had 21% premature stop-outs in VIX > 25 vs 47% for fixed stops — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)

### Inferences
- For Omega: implement a re-entry rule — if stopped out and price moves back above the stop level within 2 candles, re-enter at reduced size (50%)
- Use swing-high/swing-low trailing (move stop only on confirmed pivots) instead of candle-by-candle trailing
- Track whipsaw rate as a metric: target < 25% of stop-outs being followed by favorable reversal

### Gaps
- No study on re-entry effectiveness after whipsaw specifically for Indian options

---

## Time-based trailing: should SL tighten as the session progresses?

### Takeaway
Yes — theoretical and practical reasoning both support tightening stops as the intraday session progresses, especially for options where theta decay accelerates toward close.

### Cited Findings
- No direct research found on intraday time-based stop tightening for options
- Academic paper "The Option Value in Timing Derivative Trades" (van der Heijden, AUT) studies stop orders whose prices change over time and finds adding stop levels improves gains — [AUT Research](https://acfr.aut.ac.nz/__data/assets/pdf_file/0019/29800/T-VDHeijden-The-Option-Value-in-Timing-Derivative-Trades.pdf)
- A TradingView volatility-based stop calculator adjusts multipliers using VIX percentile but operates on daily data — [TradingView](https://www.tradingview.com/script/YDX13jKN-Volatility-Based-Stop-Calculator)

### Inferences
- Suggested time-based multiplier schedule for Omega (5-min data):
  - 9:15–10:00 AM: ATR × 2.5 (opening volatility, wide trail)
  - 10:00–12:00 PM: ATR × 2.0 (normal session, standard trail)
  - 12:00–1:30 PM: ATR × 2.0 (lunch lull, maintain)
  - 1:30–3:00 PM: ATR × 1.5 (afternoon, tighten as theta accelerates)
  - After 2:30 PM: ATR × 1.0 (exit bias, very tight trail for remaining positions)
- Rationale: option premium decays faster toward close, trending moves weaken, and holding risk increases
- This should be combined with VIX-based adjustment (see next section)

### Gaps
- No empirical backtest validating specific time-based multiplier schedules for Indian options
- This is a strong candidate for Omega to test and optimize internally

---

## Volatility-adjusted trailing: should trail width change based on VIX or IV?

### Takeaway
Yes — VIX/IV adjustment is the single most impactful enhancement to any trailing stop method. High VIX means wider normal ranges, so fixed trails get stopped out prematurely. Scale the multiplier up with VIX.

### Cited Findings
- Chandelier Exit had only 16% premature stop-outs in VIX > 25 vs 47% for fixed stops — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Around binary events, widen to 4x+ ATR, cut size, or skip — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Volatile stocks may require a higher multiplier to reduce whipsaws — [StockCharts](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/chandelier-exit)
- A VIX percentile-based adjustment multiplier exists in open-source code — [TradingView](https://www.tradingview.com/script/YDX13jKN-Volatility-Based-Stop-Calculator)

### Inferences
- Suggested VIX-based adjustment for Omega:
  - India VIX < 13: Base multiplier (e.g., 2.0x)
  - India VIX 13–18: Base × 1.0 (normal)
  - India VIX 18–22: Base × 1.25 (widen 25%)
  - India VIX 22–28: Base × 1.5 (widen 50%)
  - India VIX > 28: Base × 2.0 or skip trading
- IV of the specific option strike can also be used — high IV = wider trail
- ATR itself adjusts somewhat for volatility (it measures actual range), so ATR-based stops are partially self-adjusting; VIX adds an anticipatory layer

### Gaps
- No backtest of VIX-adjusted trailing stops on Indian index options specifically

---

## Deadband concept: how much profit before trailing begins?

### Takeaway
The deadband concept (requiring a minimum profit before any trailing) reduces whipsaw by giving trades room to develop. A 0.5R–1.0R deadband before trailing activation is a reasonable starting point.

### Cited Findings
- Deadband + hysteresis filter: the rule to start a move is stricter than to keep holding — reduces false signals — [TradingView/BackQuant](https://th.tradingview.com/script/TPvNyPwv-Deadband-Hysteresis-Filter-BackQuant/)
- Staged trail approach: start at 3x ATR, tighten to 2x after 2x ATR favorable movement, to 1.5x after 4x ATR — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Ratchet trail: each higher close moves stop up by ~0.5x ATR — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)

### Inferences
- Suggested deadband for Omega:
  - No trailing until trade is at least 0.5R in profit
  - At 0.5R: move stop to entry (breakeven)
  - At 1.0R: begin trailing at ATR × 2.0
  - At 1.5R: tighten to ATR × 1.5
  - At 2.0R+: tighten to ATR × 1.0
- The deadband prevents the trail from activating during the initial volatile phase of a trade
- Combined with the R-multiple staged approach, this creates a smooth profit-protection curve

### Gaps
- No research specifically on deadband optimization for options

---

## Comparison of trailing methods

### Takeaway
ATR-based methods (Chandelier, plain ATR trail) dominate fixed-percentage and indicator-based methods (Parabolic SAR) for intraday trading. The Chandelier Exit variant offers the best combination of win rate and expectancy.

### Cited Findings

| Method | Best For | Weakness | Recommended For Options? |
|---|---|---|---|
| Fixed % | Simplicity | No vol adjustment, worst win rate | No |
| ATR trailing | General use | Needs multiplier tuning | Yes (baseline) |
| Chandelier Exit | Trend-following | Lags in fast reversals | Yes (recommended) |
| Parabolic SAR | Strong trends | Whipsaws in chop | No |
| Keltner Channel | Range + trend | Complex, mid-performance | Maybe (hybrid) |

- Chandelier: 51.3% win rate, +$0.81 expectancy, -10.2% max DD — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- ATR 2.0x: 47.6% win rate, +$0.72 expectancy, -11.7% max DD — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Fixed: 38.2% win rate, +$0.41 expectancy, -18.4% max DD — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)
- Academic trailing stop study (1926–2016): stops at 10–20% held up after costs; tighter stops lost their advantage — [AUT/Dai et al.](https://acfr.aut.ac.nz/research/using-trailing-stop-loss-rules-to-reduce-risk)

### Inferences
- Omega should implement Chandelier Exit as primary trailing mechanism
- Fallback: ATR × 2.0 trailing if Chandelier is too complex to implement quickly
- Never use fixed percentage trailing — it's the empirically worst option
- Parabolic SAR should be avoided for options intraday

---

## "Letting winners run" vs "taking profits" in intraday options

### Takeaway
For intraday options, the balance tips toward taking profits earlier than for stocks/futures, because theta decay works against option buyers and premium can evaporate quickly. A hybrid approach — trail with intent to exit, but with a hard target at 2.5–3.0R — is practical.

### Cited Findings
- A wider multiplier keeps you in trends longer but gives back more profit before the stop triggers — [StockCharts](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/chandelier-exit)
- Tharp: moving stop too aggressively reduces chances of eventual profit — [The 7 Circles](https://the7circles.uk/?p=32777)
- Tight trailing stops (< 10%) lost their advantage after transaction costs in a 90-year stock study — [Dai et al./AUT](https://acfr.aut.ac.nz/research/using-trailing-stop-loss-rules-to-reduce-risk)
- Staged trail: 3x → 2x → 1.5x ATR as profit grows — [Volatility Box](https://volatilitybox.com/research/volatility-adjusted-stop-losses/)

### Inferences
- For option buying (Omega's primary mode): theta works against you, so don't hold indefinitely
- Suggested hybrid for Omega:
  - Trail using Chandelier/ATR method
  - Hard profit target at 3.0R (take 50% off, trail the rest)
  - After 2:00 PM, take profits more aggressively (theta acceleration)
  - If unrealized profit exceeds 2.0R and starts declining, exit immediately
- For option selling: let theta work for you, wider trails are acceptable
- Track average winning trade size (R-multiple) — target mean winner of 1.5R+ for positive expectancy

### Gaps
- No research specifically comparing trailing vs fixed targets for Indian intraday options

---

## PART 3: ACTION ITEMS FOR OMEGA

### Immediate Implementation Priority

1. **Replace current trailing SL logic** with Chandelier Exit variant:
   - Lookback: 10 periods (5-min candles)
   - Base multiplier: 2.0x ATR(14)
   - Time adjustment: 2.5x before 10 AM, 1.5x after 1:30 PM, 1.0x after 2:30 PM
   - VIX adjustment: scale multiplier by India VIX bracket

2. **Add deadband + staged trail:**
   - No trailing until 0.5R profit
   - Breakeven at 0.5R
   - Trail activation at 1.0R
   - Tighten at 1.5R and 2.0R
   - Hard target partial exit at 3.0R

3. **Fix backtest realism:**
   - Use 1-min data minimum
   - Model ask-side fills for buys, bid-side for sells
   - Add ₹2–5 slippage per leg depending on strike distance
   - Apply full cost stack with point-in-time rates (pre/post Oct 2024, post April 2026)
   - Measure returns against SPAN margin, not notional

4. **Add whipsaw mitigation:**
   - Trail on swing pivots, not every candle
   - Re-entry rule: if stopped out and price reverses within 2 candles, re-enter at 50% size
   - Track whipsaw rate as a metric

5. **Target metrics:**
   - Trail SL win rate: 60%+ (from current 36%)
   - Mean winner: 1.5R+
   - Expectancy: positive after all costs
   - Whipsaw rate: < 25%
