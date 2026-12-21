# NSE Microstructure & Options Greeks Management for Intraday Indian Index Options

## Gamma Exposure (GEX) and Intraday Impact on NIFTY/BANKNIFTY

### Takeaway
GEX formula is straightforward (gamma x OI x spot^2), but its predictive power for NIFTY/BANKNIFTY intraday moves is unproven. Vendor dashboards assume dealer positioning without observing it, making regime reads unreliable.

### Cited Findings
- Common formula: GEX per strike = gamma x open_interest x spot^2 x 1%, summed across the chain. Calls are assigned +1 (dealers assumed short), puts -1 (dealers assumed long). Results expressed in INR crore of hedging notional per 1% move — [StockMojo GEX](https://stockmojo.in/gamma-exposure/nifty); [FNOLab GEX Guide](https://fnolab.com/learn/gex-gamma-exposure)
- Positive net GEX = "stabilizing, range-oriented positioning bias"; negative net GEX = "amplified moves bias." Neither sign predicts direction — [Draconic.ai NIFTY GEX](https://draconic.ai/tools/nifty-gamma-exposure)
- Call walls described as intraday resistance, put walls as support — these are heuristics, not validated results — [JustTicks GEX](https://justticks.in/gamma-exposure/nifty)
- Draconic.ai states GEX is "not a direct measurement of dealer inventories" and PCR "does not identify who bought or sold" — [Draconic.ai](https://draconic.ai/tools/nifty-gamma-exposure)
- Only testable framework found: a GitHub project that builds dealer GEX for Nifty 50 and tests whether it explains intraday momentum/volatility on expiry day — [ShockXR/Nifty-Expiry-Gamma-Exposure](https://github.com/ShockXR/Nifty-Expiry-Gamma-Exposure)
- Example snapshot (Jul 2026): NIFTY net GEX +33,828 (model units / 10M). Largest +gamma strike at 24,400. PCR(OI) 0.81 described as "mildly call-heavy" — [Draconic.ai](https://draconic.ai/tools/nifty-gamma-exposure)

### Inferences
- The sign convention drives the entire regime read — any algo using GEX must backtest the assumption that dealers are net short calls and net long puts
- Intraday OI changes are not attributed to dealers vs end users, so real-time GEX flips are approximations
- GEX may add value as a strike-level OI concentration measure (identifying walls) rather than as a directional predictor

### Gaps
- No peer-reviewed or backtested study found on GEX predictive power for NIFTY/BANKNIFTY
- Dealer positioning in Indian markets is opaque — no equivalent of CFTC Commitments of Traders for NSE options
- Intraday GEX flip points are model-dependent and not validated


## Max Pain Theory on Weekly Expiry

### Takeaway
Vendor backtests show BANKNIFTY closes within 100 points of max pain ~60% of weekly expiries, within 200 points ~79%. This is suggestive but not statistically rigorous — reverse causation (OI clustering where price already trades) is a plausible alternative explanation.

### Cited Findings
- 52-week BANKNIFTY backtest (Apr 2025–Mar 2026): within 50 pts = 34.6%, within 100 pts = 59.6%, within 200 pts = 78.8%. Max pain taken from Sensibull at 9:30 AM on expiry day — [BankNiftyOptions Analysis](https://bankniftyoptions-com.pages.dev/artigos/banknifty-max-pain-expiry)
- Failure weeks (200+ pts away): 8 attributed to scheduled events (RBI, results, US Fed), 2 to global shocks, 1 unexplained — [BankNiftyOptions Analysis](https://bankniftyoptions-com.pages.dev/artigos/banknifty-max-pain-expiry)
- Afternoon gravitation: average 85-point move toward max pain from 2:00–3:30 PM, 62% directional success rate — [BankNiftyOptions Analysis](https://bankniftyoptions-com.pages.dev/artigos/banknifty-max-pain-expiry)
- Conditional accuracy: ~72% within 100 pts when India VIX < 15, no event, and < 300-pt move from weekly open — [BankNiftyOptions Analysis](https://bankniftyoptions-com.pages.dev/artigos/banknifty-max-pain-expiry)
- Academic evidence for pinning is "mixed and strongest for individual stocks with concentrated OI, weaker for liquid indices" — [InCredMoney](https://www.incredmoney.com/knowledge-center/share-market/max-pain-theory-in-options/)
- Max pain level shifts as participants close, roll, or create positions before expiry — [IndMoney](https://www.indmoney.com/learn/fno/max-pain-in-options)
- Nifty weekly expiry moved to Tuesday from 1 September 2025 — [Navia](https://navia.co.in/blog/weekly-fo-expiry-insights/)

### Inferences
- Max pain works best as a probabilistic anchor on low-VIX, non-event expiry days — not a universal magnet
- The 2 PM directional trade toward max pain (62% win rate) is actionable but needs stop-loss discipline for the 38% failure rate
- For algo implementation: calculate max pain at market open, use as a soft target with declining weight as expiry approaches if price diverges significantly

### Gaps
- No Nifty-specific backtest found (only BANKNIFTY)
- No peer-reviewed statistical study with proper controls (random-walk baseline)
- Afternoon gravitation figures lack disclosed methodology
- Reverse causation not tested: OI may cluster where price already sits


## Order Flow Analysis: OI Buildup/Unwinding for Directional Signals

### Takeaway
The standard 4-quadrant OI-price framework (long buildup, short buildup, short covering, long unwinding) is a useful positioning read but cannot reliably separate institutional from retail flow using public NSE data.

### Cited Findings
- Four combinations: rising OI + rising price = long buildup; rising OI + falling price = short buildup; falling OI + rising price = short covering; falling OI + falling price = long unwinding — [NiftyTrader](https://www.niftytrader.in/markets/how-to-read-open-interest-correction/); [IndMoney](https://www.indmoney.com/learn/fno/open-interest-in-options)
- Short covering rallies may lack staying power without fresh buying — [NiftyTrader](https://www.niftytrader.in/markets/how-to-read-open-interest-correction/)
- Expiry distorts OI signals — participants close, roll, or hedge positions with little directional conviction — [TradingView Analysis](https://in.tradingview.com/chart/HDFCBANK/BNJO84nN-Open-Interest-Option-Chain-Analysis/)
- OI can rise from hedging rather than directional bets — [TradingView](https://in.tradingview.com/chart/HDFCBANK/BNJO84nN-Open-Interest-Option-Chain-Analysis/)
- When FII index futures/options data aligns with OI signals, conviction is higher — single vendor assertion — [NiftyTrader](https://www.niftytrader.in/markets/fo-build-up-november-3-sbi-biocon-lead/)
- NSE publishes participant-wise OI (FII/DII/client/proprietary) in daily bhavcopy — this is the only public source for institutional vs retail positioning

### Inferences
- Best used as a confirmation indicator alongside price action, volume, and participant-wise data
- For algo: track strike-level OI changes at 5-minute intervals, flag strikes where OI buildup exceeds 2x the rolling average as potential support/resistance
- Cross-reference with NSE's participant-wise OI data (FII long/short ratio in index futures) for institutional bias

### Gaps
- No reliable method to separate institutional from retail flow in real-time option chain data
- No study quantifying the predictive value of OI buildup signals for NIFTY/BANKNIFTY


## Put-Call Ratio (PCR) as a Signal

### Takeaway
PCR is a contrarian sentiment indicator. The most common framework: neutral zone 0.85–1.15, below 0.85 = overbought (bearish), above 1.15 = oversold (bullish). Exact thresholds vary by source and should be calibrated to recent market regime.

### Cited Findings
- One framework: neutral band 0.95–1.05, below 0.95 = overbought/bearish, above 1.05 = oversold/bullish — [Business Standard](https://www.business-standard.com/article/markets/put-call-ratios-indicating-a-quick-recovery-115090800497_1.html)
- Wider normal range: 0.85–1.15, signal strengthens further from 1.0 — [5Paisa](https://www.5paisa.com/blog/how-pcr-ratio-affects-nifty-movement)
- TradingView custom indicator: 1.4 overbought, 0.6 oversold, with 1.8/0.4 as extremes — [TradingView](https://in.tradingview.com/chart/NIFTY1%21/jtRE4haP-PCR-in-Trading)
- Recent examples: Nifty PCR at 0.61 with 23,700 as pivot (Sep 2026); PCR at 0.68 with index below 23,400 (Sep 2026) — [5Paisa Weekly Reports](https://www.5paisa.com/blog/nifty-weekly-expiry-8-september-2026-pcr-slips-to-0.61)
- Multiple sources recommend pairing PCR with RSI, strike-level OI, India VIX, and price action — [5Paisa](https://www.5paisa.com/blog/complete-guide-to-putcall-ratio); [NiftyInvest](https://niftyinvest.com/put-call-ratio/guide)

### Inferences
- For algo: use PCR as a regime filter, not a standalone signal. PCR < 0.7 suggests extreme call buying (potential mean reversion setup); PCR > 1.3 suggests extreme put buying (potential bounce)
- PCR should be tracked at both aggregate and strike-level (where the OI concentration is)
- Real-time PCR changes (not just EOD) matter for intraday — a rapidly falling PCR during an up-move may signal exhaustion

### Gaps
- No rigorous backtest of PCR threshold-based trading returns for NIFTY
- Thresholds may need recalibration post-SEBI weekly options restructuring


## Weekly Expiry Dynamics: Theta Decay on 0DTE and 1DTE

### Takeaway
Theta decay accelerates sharply in the final hours of 0DTE, with the afternoon rate estimated at 4-5x the morning rate. No NSE-specific intraday theta curve data was found — all quantitative estimates come from US markets (SPY/SPX).

### Cited Findings
- Standard theta formula: proportional to 1/sqrt(T) for ATM options — a simplified approximation that doesn't capture intraday steepening — [FlashAlpha](https://flashalpha.com/concepts/theta-decay)
- 0DTE afternoon acceleration: by 2 PM the hourly decay rate roughly doubles vs morning; by 3:30 PM it reaches 4-5x the morning rate (US market figures) — [FlashAlpha](https://flashalpha.com/articles/zero-dte-options-api-real-time-0dte-analytics)
- Illustrative per-hour losses: $0.80–$1.20 for 1:00–2:30 PM ET on SPY 0DTE (not transferable to NIFTY without adjustment) — [MarketXLS](https://marketxls.com/blog/0dte-theta-decay-what-every-trader-should-know)
- Theta decay on weekly NIFTY options can exceed Rs 100 per lot per day near expiry — [OneTradeJournal](https://onetradejournal.com/strategies/gamma-scalping-strategy)

### Inferences
- For NIFTY 0DTE: buying ATM options after 1:30-2:00 PM IST is likely unprofitable unless a strong directional move is expected, because theta acceleration in the last 90 minutes will eat into gains
- For sellers: the last 2 hours are where the most theta is collected — but gamma risk is also highest
- Practical rule: on expiry day, option buying should be completed before 12:00 PM IST to have enough time for the trade to work before theta acceleration kicks in

### Gaps
- No NSE-specific intraday theta decay curve found — all quantitative data is from US markets
- Need to build own intraday theta curve from historical NIFTY option chain snapshots


## Institutional vs Retail Positioning: Smart Money Flow from OI Data

### Takeaway
NSE publishes daily participant-wise OI data (FII/DII/Client/Proprietary). FII index futures long-short ratio is the most watched proxy for institutional bias. Real-time identification is not possible from public data.

### Cited Findings
- NSE daily bhavcopy includes participant-wise open interest: FII, DII, Client, Proprietary categories for index futures and options — NSE website (no specific article)
- When FII index futures and options data aligns with OI buildup signals, conviction is higher — vendor assertion — [NiftyTrader](https://www.niftytrader.in/markets/fo-build-up-november-3-sbi-biocon-lead/)
- OI data is aggregated by strike and contract — attributing positions to smart money requires separate FII/DII participant data — [TradingView](https://in.tradingview.com/chart/HDFCBANK/BNJO84nN-Open-Interest-Option-Chain-Analysis/)

### Inferences
- Algo approach: track FII index futures net long/short from daily NSE data. FII net long > 60% of their total OI = bullish bias; < 40% = bearish bias
- Combine with option chain data: if FII is net long in futures AND call OI is building at higher strikes, that's a stronger bullish signal
- Proprietary trading firms' positioning (also in bhavcopy) can signal short-term directional bets

### Gaps
- No real-time institutional flow data available publicly
- FII/DII data is published after market hours, limiting intraday use
- No study found that quantifies the predictive power of FII positioning for next-day NIFTY returns


## SEBI's Weekly Options Restructuring and BANKNIFTY Liquidity Impact

### Takeaway
SEBI's one-weekly-per-exchange rule (Nov 2024) killed BANKNIFTY weekly options. NSE retained only NIFTY 50 weeklies (Tuesday expiry). BANKNIFTY now has only monthly expiry, significantly reducing its options liquidity.

### Cited Findings
- Rule effective November 20, 2024: each exchange limited to one benchmark index with weekly expiry. NSE chose NIFTY 50 — [Zerodha Z-Connect](https://zerodha.com/z-connect/business-updates/sebis-new-rules-for-index-derivatives-heres-whats-changing)
- Last BANKNIFTY weekly expiry was November 13, 2024. MIDCPNIFTY and FINNIFTY weeklies also discontinued — [Motilal Oswal](https://motilaloswal.com/blog-details/nse-discontinues-weekly-derivatives-on-bank-nifty-nifty-midcap-select-and-finnifty/22975)
- BANKNIFTY accounted for 47% of NSE's daily options premium turnover in H1 FY25 — [5Paisa](https://5paisa.com/news/sebi-directive-to-end-bank-nifty-weekly-options-impact-on-nse-volumes)
- May 2025: SEBI further restricted all equity derivatives expiries to Tuesdays or Thursdays only — [Business Standard](https://www.business-standard.com/markets/news/sebi-limits-equity-derivatives-expiry-to-tuesdays-and-thursdays-125052601285_1.html)
- Nifty 50 expected to gain options interest; BANKNIFTY options volume expected to decline — [Angel One](https://www.angelone.in/news/market-updates/bank-nifty-weekly-expiry-bids-adieu-2)

### Inferences
- For algo trading: BANKNIFTY options now only suitable for swing/monthly strategies, not weekly/0DTE plays
- NIFTY is the only viable index for weekly options strategies on NSE
- Wider bid-ask spreads likely on BANKNIFTY options due to reduced volume — increase slippage assumptions in backtests
- SENSEX weeklies on BSE remain an alternative for banking sector exposure via weekly options

### Gaps
- No hard post-implementation volume/liquidity data found for BANKNIFTY options after Nov 2024
- Impact on BANKNIFTY bid-ask spreads not quantified


## 15:10–15:30 Session Behavior for Options (Gamma Risk, Pin Risk)

### Takeaway
The final 20 minutes are the most dangerous window for expiry-day options. Gamma for near-ATM 0DTE options can be 10-40x that of 30-DTE options, and the closing auction (3:15-3:35 PM) can cause 100-150 point jumps in NIFTY that determine settlement.

### Cited Findings
- Near expiry, gamma for near-ATM options can reach 10-40x the gamma of the same option with 30 days remaining — [Groww Expiry Day Trading](https://groww.in/blog/expiry-day-trading)
- Nifty can spike 150 points in 10 minutes during a late-session unwind — [Groww](https://groww.in/blog/expiry-day-trading)
- Closing auction example: continuous trading ended at 3:15 PM with Nifty around 24,450-24,460; closing auction settled at 24,614.90 — a ~150-point jump — [Multibagg.ai](https://www.multibagg.ai/market-pulse/articles/nifty-expiry-cas-options-impact-cmsygcmg1181t0zo56s3085q1)
- Pin risk: index settling near strikes with heavy OI. Requires high liquidity and concentrated OI; does not happen every expiry — [Ventura Securities](https://www.venturasecurities.com/?p=44687)
- From 2:00–3:30 PM, focus shifts to squaring off and managing gamma risk — [Multibagg.ai](https://www.multibagg.ai/market-pulse/articles/nifty-options-expiry-tuesday-sideways-cmsy7ms1f00gw0zmzcepmle1f)
- Settlement uses the closing auction price, not the last traded price — [EquitiesIndia](https://equitiesindia.com/learn/derivatives/expiry-day-mechanics)

### Inferences
- Algo must have hard exit rules before 3:10 PM on expiry day for naked option positions
- The closing auction can move settlement 100+ points from the last continuous-trading price — this means options that look OTM at 3:15 can become ITM at settlement
- For credit spreads expiring near ATM: close by 3:00 PM to avoid pin risk and auction surprises
- Consider the closing auction as a separate risk event — the algo should not hold positions through it unless hedged

### Gaps
- No systematic study of closing auction impact on options settlement
- Frequency of pin risk events on NIFTY not quantified


## Theta Decay Curve: When Does Buying Become Unprofitable?

### Takeaway
The critical crossover where theta > potential delta gain depends on DTE and time of day. As a general rule: avoid buying ATM options with < 1 DTE after 1:00 PM, and with 0 DTE after 11:00 AM, unless expecting a large directional move (> 1% in NIFTY).

### Cited Findings
- Theta proportional to 1/sqrt(T): ATM theta roughly doubles when DTE halves — standard options theory
- 0DTE afternoon decay rate is 4-5x the morning rate (US market data) — [FlashAlpha](https://flashalpha.com/concepts/theta-decay)
- Weekly NIFTY theta can exceed Rs 100/lot/day near expiry — [OneTradeJournal](https://onetradejournal.com/strategies/gamma-scalping-strategy)
- Dynamic exit framework threshold: exit if theta turns negative for the position, or if theta falls below 10% of entry theta — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)

### Inferences
- Practical breakeven rule for 0DTE ATM NIFTY options: if theta is Rs 100/lot and the option has 4 hours left, the underlying needs to move enough to generate > Rs 100 in delta gains. With ATM delta ~0.5 and lot size 25, a 1-point NIFTY move = Rs 12.5 in option value. So NIFTY needs to move > 8 points just to break even on theta for 1 hour
- After 2:00 PM on 0DTE, theta may be Rs 200-300/lot/hour — requiring 16-24+ NIFTY points per hour to break even
- For the algo: implement a "theta budget" — only enter long options when expected move (from your signal) > 2x the theta cost for the expected holding period

### Gaps
- No NIFTY-specific intraday theta decay data found — the breakeven calculations above use approximations
- Need to build empirical theta curves from historical option chain data


## IV Crush Patterns: When Does IV Expand/Contract for NIFTY Options?

### Takeaway
IV inflates before scheduled events (Budget, RBI policy, elections, results) and can drop 10+ percentage points within hours of resolution. No reliable intraday IV cycle was found for normal (non-event) days.

### Cited Findings
- Illustrative IV crush: NIFTY 23500 call IV dropped from ~24% to ~14% (10 pp) around Budget 2025, causing a Rs 45/unit loss despite a 60-point favorable move — [OneTradeJournal](https://onetradejournal.com/glossary/iv-crush)
- IV tends to inflate before scheduled events (Budget, RBI, elections, quarterly results) and deflate within the first 1-2 hours of resolution — [OneTradeJournal](https://onetradejournal.com/glossary/iv-crush)
- No fixed event-day IV range exists — [OneTradeJournal](https://onetradejournal.com/glossary/iv-crush)
- ATM vega near Rs 12-15 per unit; on a 65-unit lot, that's ~Rs 975 per 1% IV move — [IndMoney](https://www.indmoney.com/learn/fno/vega-in-options)
- After a 40%+ IV crush, consider exiting because profit is largely captured — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- When IV is in the 80th percentile, prefer selling strategies (credit spreads, iron condors) — [Groww](https://groww.in/blog/how-to-trade-options-when-iv-is-in-the-80th-percentile)

### Inferences
- For the algo: track India VIX as a proxy for NIFTY IV. When India VIX > 80th percentile of its 20-day range, favor selling strategies. When < 20th percentile, favor buying
- Pre-event: avoid buying options when IV is elevated (IV rank > 50). Instead, sell or use spreads
- Intraday on non-event days: IV tends to be slightly higher at open (uncertainty) and compress mid-day. This is anecdotal and needs validation from data
- Vega risk is highest for longer-dated options — for intraday credit spreads, use the current week's expiry to minimize vega exposure

### Gaps
- No systematic study of NIFTY intraday IV patterns on non-event days
- No IV percentile database specific to NIFTY weekly options


## Delta-Based Exits: Should You Exit When Delta Drops Below a Threshold?

### Takeaway
Exiting when position delta falls outside the -0.20 to +0.20 range (for delta-neutral strategies) or below 0.30 (for directional longs) is a reasonable heuristic. The key insight: a falling delta on a long option means the market is moving against you AND theta is accelerating.

### Cited Findings
- Dynamic exit framework: target delta near 0 for spreads. Acceptable range -0.20 to +0.20. |Delta| > 0.30 = high directional risk — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- Best-practice alert at |Delta| > 0.25 — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- Exit if gamma > 0.10 and front expiry < 5 days — gamma risk compounds with time decay — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- Gamma example values: 0.02 at 10 DTE, 0.06 at 5 DTE, 0.15 at 2 DTE — exponential growth near expiry — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)

### Inferences
- For directional long ATM options: if delta drops from 0.50 to below 0.30 (option moving OTM), exit — the theta drag now outweighs the probability of recovery
- For credit spreads: if position delta exceeds |0.25|, the short strike is being tested — consider adjustment or exit
- Algo implementation: calculate real-time delta from option chain snapshots. Set hard exit at delta < 0.25 for longs, with a time decay multiplier (stricter threshold as expiry approaches)

### Gaps
- No backtest of delta-threshold exits on NIFTY options
- Optimal delta thresholds likely vary by DTE and IV regime


## Gamma Scalping Feasibility for Small Accounts

### Takeaway
Gamma scalping is capital-intensive and cost-heavy. For accounts under Rs 5 lakh trading NIFTY options, transaction costs (brokerage + STT + spreads) and theta decay likely exceed gamma scalping profits.

### Cited Findings
- Theta decay on weekly NIFTY options can exceed Rs 100/lot/day near expiry — profits from gamma scalping must consistently outpace this — [OneTradeJournal](https://onetradejournal.com/strategies/gamma-scalping-strategy)
- Weekly options have highest gamma but also highest theta — a tradeoff that makes the strategy high-maintenance — [Strike.money](https://www.strike.money/options/gamma-scalping)
- SEBI regulations have reduced available leverage for intraday trading — [TradingView](https://in.tradingview.com/chart/BANKNIFTY/LdJkRMNW-Small-Account-Challenges-for-Indian-Traders/)
- Frequent intraday trading becomes unviable when costs exceed potential profits — [TradingView](https://in.tradingview.com/chart/BANKNIFTY/LdJkRMNW-Small-Account-Challenges-for-Indian-Traders/)

### Inferences
- Minimum viable capital for gamma scalping NIFTY: likely Rs 10 lakh+ (need to hold ATM straddle/strangle + margin for futures hedges + buffer for drawdowns)
- For the user's 1L-2L account size: gamma scalping is not recommended. The theta bleed + transaction costs will eat the account
- Better alternative at small scale: use gamma awareness (tracking where gamma is highest) to time entries, rather than running a full gamma scalping strategy

### Gaps
- No worked example with actual NIFTY lot sizes, margins, and transaction cost breakdown
- No backtest of gamma scalping returns on NIFTY with realistic costs


## Vega Risk Management for Intraday Credit Spreads

### Takeaway
For intraday credit spreads, use the nearest weekly expiry to minimize vega exposure. Exit after capturing 50-75% of max premium, or if IV rises 20%+ from entry. Defined-risk structures (iron condors, credit spreads) are essential — naked selling is too risky.

### Cited Findings
- Credit spreads benefit from IV crush — sellers want IV to fall — [OneTradeJournal](https://onetradejournal.com/glossary/iv-crush)
- Rough iron condor example: Rs 2,500-3,500 net premium per lot on a 100-point spread, exit at 50-75% of max profit or at 2x credit collected as stop — [NiftyTrader](https://www.niftytrader.in/markets/wp-json/wp/v2/posts/26283)
- Vega > Rs 20 per point with rising IV = high risk — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- After 40%+ IV crush, consider exit (profit largely captured) — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- When IV is in the 80th percentile, prefer selling strategies — [Groww](https://groww.in/blog/how-to-trade-options-when-iv-is-in-the-80th-percentile)

### Inferences
- Algo rules for intraday credit spreads:
  1. Enter when IV rank > 50 (premiums are rich)
  2. Use current week expiry (lowest vega)
  3. Exit at 50% of max profit (time-tested rule from options literature)
  4. Hard stop at 2x premium collected
  5. If IV rises 20%+ from entry, exit regardless of P&L
- Avoid selling on event days unless using wide iron condors with defined risk
- Position size: risk no more than 2% of capital per spread

### Gaps
- No NIFTY-specific backtest of credit spread returns with these parameters
- Bid-ask spread costs on NIFTY weekly options not quantified


## When NOT to Buy Options (Theta > Potential Delta Gain)

### Takeaway
The "no-buy zone" depends on DTE and time of day. Rules of thumb: don't buy 0DTE after 1:30 PM IST, don't buy 1DTE after 2:30 PM IST, unless your expected move > 2x the theta cost for the holding period.

### Cited Findings
- 0DTE: afternoon theta rate is 4-5x the morning rate — [FlashAlpha](https://flashalpha.com/concepts/theta-decay)
- Theta proportional to 1/sqrt(T): decay accelerates hyperbolically as T approaches 0 — standard Black-Scholes
- Dynamic exit: exit if theta turns negative or falls below 10% of entry — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- Time acceleration thresholds: 2 DTE or less = extreme; 3-5 DTE = high; 6-7 DTE = moderate — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)

### Inferences
- **No-buy matrix for ATM NIFTY options (approximate):**
  - 0 DTE: Don't buy after 1:30 PM IST (unless expecting > 50 NIFTY points move)
  - 1 DTE: Don't buy after 2:30 PM IST (unless expecting > 30 NIFTY points move)
  - 2 DTE: Buying viable throughout the day, but exit before close if no move
  - 3+ DTE: Standard theta considerations apply
- For the algo: calculate theta cost per hour at entry time. If theta_cost_per_hour > (expected_move x delta x lot_size) / expected_hold_hours, do not enter
- Selling is the mirror: the no-buy zone for buyers is the optimal entry zone for sellers

### Gaps
- These are approximations based on US market data adapted to NIFTY — need validation from actual NIFTY option chain data
- Expected move calculation needs a volatility model (e.g., India VIX based)


## Optimal Hold Time for Bought ATM Options Based on Theta/Gamma Tradeoff

### Takeaway
No universal optimal hold time exists. The practical framework: for bought ATM options on NIFTY, the sweet spot is entering with 2-5 DTE and holding no more than 2-4 hours intraday. Beyond that, theta erosion outpaces the gamma benefit unless a strong trend develops.

### Cited Findings
- Long gamma = long options = negative theta. Gamma offsets theta only if the underlying moves enough — [Tastylive](https://tastylive.com/shows/best-practices/episodes/the-battle-of-theta-and-gamma-03-18-2019)
- Near expiry, both theta and gamma intensify, but vega decreases — [Longbridge](https://longbridge.com/academy/options/blog/a-comprehensive-guide-to-option-greeks-understanding-delta-gamma-and-theta-risk-metrics-100060)
- ATM options nearing expiry have very high gamma — price swings can be drastic — [TickerTape](https://tickertape.tdameritrade.com/trading/options-greeks-gamma-theta-volatility-18549)
- Exit decision tree: profitable + 2 DTE or less = exit; profitable + theta positive + > 5 DTE = hold; losing + theta negative = exit — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- Conservative preset: max 14 days in trade; balanced: 30 days; aggressive: 21 days — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- Profit target: consider exit at 80% of target, hard exit at 100% — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)
- P&L velocity: exit at 30%+ drawdown from peak P&L — [Dynamic Exit Guide](https://johnhalz.github.io/trade_calc/DYNAMIC_EXIT_GUIDE)

### Inferences
- **Recommended algo parameters for bought ATM NIFTY options:**
  - Entry: 2-5 DTE preferred (balances gamma benefit vs theta cost)
  - Intraday max hold: 4 hours (after which theta drag becomes material)
  - Profit target: 50-80% of theoretical max (based on expected move)
  - Stop loss: 30% of premium paid
  - Time stop: exit if no movement after 2 hours (theta burning with no gamma payoff)
  - Expiry stop: close all long positions by 1:00 PM on expiry day
- The gamma-theta tradeoff favors buying options in the morning session (9:15-11:30 AM) when IV is typically slightly elevated and theta has not yet accelerated
- For the user's trading style (aggressive, 10K-1L/trade): focus on 2-3 DTE ATM options with tight time stops

### Gaps
- No NIFTY-specific backtest of optimal hold times
- The "sweet spot" is estimated, not empirically validated
- Need to account for India-specific factors: lunch-hour low volume, closing auction dynamics
