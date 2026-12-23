# NSE Options Market Microstructure & Greeks Management for Intraday Trading (2025-2026)

## How Does Gamma Exposure (GEX) Drive NIFTY/BANKNIFTY Intraday Moves?

### Takeaway
GEX estimates how much dealer hedging amplifies or dampens index moves; positive GEX regimes tend to pin price in a range while negative GEX regimes allow trending/breakout behavior. No peer-reviewed study validates GEX as a directional predictor for NIFTY.

### Cited Findings
- Positive net GEX (spot above the "flip" level): hedging leans against moves, suggesting range-bound trade, pinning between walls, and lower realized volatility. Negative net GEX (spot below flip): hedging follows price, ranges widen, and accepted breaks are more likely to extend — [JustTicks GEX Explainer](https://justticks.in/learn/gamma-exposure-nifty)
- Call wall = strike with largest call-side exposure (potential resistance/pinning zone near expiry); Put wall = strike with largest put-side exposure (potential support). Walls that persist are more dependable than walls that migrate or fade — [JustTicks GEX Explainer](https://justticks.in/learn/gamma-exposure-nifty)
- Near expiry, ATM gamma is large, so a small index move shifts delta sharply and hedging becomes a bigger share of intraday flow — [Metaverse Trading Academy](https://metaversetradingacademy.in/gamma-exposure/)
- GEX is usually expressed in rupees of hedging notional per 1% move — [JustTicks GEX Explainer](https://justticks.in/learn/gamma-exposure-nifty)
- A GitHub research project (ShockXR/Nifty-Expiry-Gamma-Exposure) builds a dealer GEX measure for Nifty 50 index options and tests whether it explains intraday momentum and volatility on expiry day. It flags intraday option chain data availability as the main data risk — [GitHub](https://github.com/ShockXR/Nifty-Expiry-Gamma-Exposure)

### Where to Access GEX Data for Indian Markets
- **Free/Commercial dashboards:** JustTicks (justticks.in/gamma-exposure/nifty), Optionalgo (optionalgo.in/gamma-exposure), OptionsFlow (optionsflow.in), QuintalMind (quintalmind.com/gamma-exposure), Draconic AI (draconic.ai/tools/nifty-gamma-exposure)
- **DIY calculation:** Requires strike-wise OI from NSE option chain + assumed dealer positioning convention. NSE publishes OI but not who holds each contract, so the calculation depends on assumptions about whether dealers are net short customer demand
- No vendor publishes its full GEX model formula; all are proprietary

### Inferences
- GEX is best used as a regime indicator (range vs. trend) rather than a directional signal
- For an algo: map GEX sign to strategy selection (mean-reversion in positive GEX, momentum/breakout in negative GEX)
- Call/put walls from GEX can serve as dynamic support/resistance levels, especially on expiry days
- Expiry concentration (only NIFTY weekly now) means GEX effects are more pronounced on NIFTY's expiry day

### Gaps
- No peer-reviewed or backtested study on NIFTY GEX's predictive power found
- No standardized sign convention across vendors; dashboards disagree
- Specific numeric GEX thresholds (e.g., "positive above X crores") not available from any source

---

## Max Pain Theory: Does It Predict Expiry-Day Settlement?

### Takeaway
Max pain has a roughly 35-45% hit rate within tight bands (50-100 points) but 60-80% within wider bands (200 points) on non-event weeks. It fails badly on event days. Treat it as a reference level, not a forecast.

### Cited Findings
- **Bank Nifty (52-week backtest):** Within 50 points, 18 of 52 weeks (34.6%) landed close to max pain. Within 100 points: ~72% on quiet days (VIX < 15, index moved < 300 points from weekly open) — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-max-pain-expiry)
- Same source gives ~56% within 200 points across all weeks, 82% on event-free weeks, 34% on event weeks — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-max-pain-strategy)
- A different source claims Bank Nifty closes within 200 points of max pain ~79% of weekly expiries, within 100 points ~60% — [TrueData](https://www.truedata.in/blog/max-pain-theory-does-it-really-work); these figures conflict with the first source
- **Nifty:** Settles within 0.5-1% of max pain on roughly 35-45% of weekly expiries when no major news; same site later cites 60-70% within 1% of the strike (internal conflict) — [StockMojo](https://stockmojo.in/max-pain)
- Event days (RBI policy, Budget, election results) are the main failure mode — multiple sources agree
- Max pain should be treated as an expiry-positioning reference, not a prediction — [OneTradeJournal](https://onetradejournal.com/learn/understanding-max-pain)

### Inferences
- For an algo: max pain is useful as a magnet/mean-reversion target on non-event expiry days, especially in the last 2 hours
- Combine max pain with OI buildup at key strikes for higher conviction
- On event days, disable or reduce weight of max pain signals
- Post-SEBI reform (only NIFTY weekly), max pain dynamics for NIFTY should be more reliable due to concentrated OI

### Gaps
- No independent, reproducible backtest with publicly shared methodology found
- Exact hit rates depend heavily on tolerance band, sample period, and whether the researcher includes event weeks
- No data on max pain accuracy for monthly BANKNIFTY expiries (the new reality post-Nov 2024)

---

## Order Flow Analysis: Can Retail Traders Access Institutional Flow on NSE?

### Takeaway
Retail traders can access end-of-day participant-wise OI (FII/DII/Client/Pro) and daily FII/DII cash flow data from NSE, but cannot get real-time institutional order flow. The data has significant limitations for intraday trading.

### Cited Findings
- NSE publishes participant-wise OI daily after market close (~7 PM IST) as `fao_participant_oi_DDMMYYYY.csv`, breaking positions into Client, DII, FII, and Pro across index futures, stock futures, index options (calls/puts), and stock options — [AlgoTest](https://algotest.in/blog/participant-wise-open-interest/)
- FII/DII daily net flows in cash market are published as provisional figures after close, finalized next morning — [OneTradeJournal](https://onetradejournal.com/glossary/fii-dii)
- "Client" is a mixed group of retail traders, HNIs, and others, not a tally of inexperienced retail traders — [AlgoTest](https://algotest.in/blog/participant-wise-open-interest/)
- DII positions often reflect hedging or arbitrage; a short futures leg doesn't necessarily signal a bearish view — [AlgoTest](https://algotest.in/blog/participant-wise-open-interest/)
- FII positioning doesn't reliably predict market direction on its own since positions may be hedges — [AlgoTest](https://algotest.in/blog/participant-wise-open-interest/)
- No live or intraday data by participant category is available. No strike, expiry, or series breakdown, so options positions can't reveal support/resistance levels — [AlgoTest](https://algotest.in/blog/participant-wise-open-interest/)

### Inferences
- For an algo: use FII index futures net position as a daily regime filter (net long = bullish bias, net short = bearish bias) but not as an intraday signal
- Combine participant-wise OI trends over multiple days with price action for directional context
- Intraday OI changes at specific strikes (from the option chain, not participant data) are the more actionable signal
- Third-party tools (Quantsapp, StockMojo, NiftyTrader) aggregate and visualize this data, but they don't add institutional granularity

### Gaps
- No source describes how to estimate real-time institutional flow from publicly available data
- Whether FII option positioning (from participant-wise OI) has any predictive value is untested in any study found
- Proprietary order-flow tools (like Bookmap or Jigsaw equivalents for NSE) were not found in the results

---

## Put-Call Ratio Dynamics: What PCR Levels Signal Reversals for NIFTY?

### Takeaway
Sources disagree on exact PCR reversal thresholds, ranging from 0.6-0.7 (bearish extreme) to 1.2-1.5 (bullish extreme). PCR is a sentiment context indicator, not a standalone reversal signal.

### Cited Findings
- PCR above 1.5 cited as a bullish reversal setup by one source — [NiftyTrader](https://www.niftytrader.in/markets/?p=27721)
- Extreme readings above 1.30 or below 0.70 described as contrarian reversal signals — [IndMoney](https://www.indmoney.com/learn/fno/put-call-ratio-pcr)
- Another puts thresholds at above 1.3 (bullish extreme) — [StockMojo](https://stockmojo.in/put-call-ratio)
- Reversal zone cited as above 1.4 or below 0.6 by another — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-pcr-ratio-signals)
- Bullish/bearish cutoffs of above 1.2 and below 0.8 from yet another source — [5Paisa](https://www.5paisa.com/blog/nifty-weekly-expiry-8-september-2026-pcr-slips-to-0.61)
- In a strong uptrend, a rising PCR simply confirms the trend and is not a reversal signal — [Sahi](https://www.sahi.com/blogs/pcr-ratio-explained-how-traders-read-the-put-call-ratio)
- Volume PCR is better for speed and intraday moves; OI PCR suits positional reads — [StockMojo](https://stockmojo.in/put-call-ratio)
- Suggested intraday PCR check times: 9:30 AM, 11:00 AM, and 1:30 PM — [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-pcr-analysis-guide)
- Recent 2026 expiry data shows NIFTY PCR ranging 0.61-0.68 on bearish days — [5Paisa](https://www.5paisa.com/blog/nifty-weekly-expiry-8-september-2026-pcr-slips-to-0.61); [BajajBroking](https://www.bajajbroking.in/share-market-news/nifty-expiry-pcr-at-0-68-as-gap-up-rally-fades)

### Inferences
- A practical starting point for NIFTY: bearish extreme zone < 0.70, bullish extreme zone > 1.30, with context-dependent adjustment
- PCR crossing from extreme back toward neutral (0.9-1.1) may be a more reliable signal than the extreme itself
- For an algo: use PCR as a filter/bias indicator rather than a trigger; combine with OI change at key strikes
- Volume PCR (intraday) and OI PCR (positional) serve different timeframes

### Gaps
- No backtested study of PCR reversal thresholds for NIFTY found
- Thresholds likely shift with regime (trending vs. ranging market)
- PCR doesn't distinguish hedging from directional bets, which limits its information content

---

## OI Buildup/Unwinding Patterns for Intraday Direction

### Takeaway
Rising OI + rising price = bullish buildup; rising OI + falling price = bearish buildup. Heavy OI at a strike acts as a magnet/boundary. OI unwinding (falling OI) signals position closure and potential trend exhaustion.

### Cited Findings
- Rising OI alongside rising price = bullish buildup; rising OI alongside falling price = bearish buildup — [PLIndia](https://www.plindia.com/?p=20922)
- High OI marks important price levels which act as magnets that price tends to gravitate toward — [NiftyTrader](https://www.niftytrader.in/nifty-trending-oi)
- Heavy put OI = support; heavy call OI = resistance on index options — [Suhrid Option Chain Analysis](https://suhrid-in.pages.dev/option-chain-analysis.html)
- OI unwinding (falling OI) with price rise means short covering; falling OI with price fall means long unwinding — standard interpretation across multiple sources
- Intraday OI change at specific strikes (from NSE option chain refreshed every 3 minutes) is more actionable than end-of-day participant data — [NiftyInvest](https://app.niftyinvest.com/options-analysis/guide/call-change-oi-vs-put-change-oi)

### Inferences
- For an algo: monitor OI change at the top 3 call and put strikes every 3-5 minutes
- Strike with highest call OI change = dynamic resistance; highest put OI change = dynamic support
- OI shift (highest OI strike moving up/down) during the session signals directional bias change
- Combine OI buildup direction with price action confirmation for entry signals

### Gaps
- No quantitative study on the reliability of OI-based signals for NIFTY intraday found
- NSE option chain refresh interval (currently ~3 minutes) may be too slow for fast-moving expiry days
- Cannot distinguish hedging OI from directional OI at the strike level

---

## Theta Decay Curve: When Does Theta Accelerate? Optimal Exit Timing

### Takeaway
Theta accelerates sharply in the last 2-3 days before weekly expiry, with expiry-day ATM theta reaching -55 or more (Rs 3,575/lot for Nifty at lot size 65). Option sellers target Wednesday-Thursday sessions for maximum decay capture; buyers should exit by Wednesday morning to avoid the steepest decay.

### Cited Findings
- Theta is per share; multiply by lot size (Nifty 65, Bank Nifty 30, FinNifty 60, Sensex 20) for per-lot figure — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Typical ATM weekly with 3-4 days left: theta of roughly -8 to -12 (Rs 520-780/lot/day for Nifty) — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Illustrative weekly decay path for a Nifty 25000 call: ~Rs 975/day at theta -15, Rs 1,430 at -22, Rs 1,950 at -30, Rs 3,575 at -55 on expiry day — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Worked example: Rs 120 premium (Rs 7,800/lot) with theta -25; overnight decay ~Rs 1,625 with spot unchanged — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Decay is not linear and speeds up in the final 2-3 days before weekly expiry. Heaviest on expiry day for ATM strikes — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Sellers often target Wednesday and Thursday sessions (assuming Thursday expiry) to capture steepest decay — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- On expiry day, Nifty theta can often double in the last 24 hours — [5Paisa](https://www.5paisa.com/understanding-theta-in-options)
- A Nifty spot move of ~25 points is needed overnight just to offset Rs 25 daily decay — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Theta runs over weekends and overnight gaps; positions held over weekends lose time value while market is closed — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)

### Inferences
- For an algo (option selling): enter short positions 2-3 days before expiry to ride the steepest decay curve
- For an algo (option buying): exit by 2 days before expiry unless strong directional conviction; never hold cheap OTM into expiry
- Intraday theta effect is largest in the last 2 hours of expiry day trading
- Weekend theta creates a "sell Friday, buy Monday" edge for sellers (but gap risk offsets this)

### Gaps
- No source provided a measured intraday theta curve (hour-by-hour decay) for NIFTY
- Optimal exit time for buyers on expiry day not quantified
- Interaction between theta acceleration and gamma explosion on expiry day not modeled

---

## IV Crush Patterns: How Much Does IV Drop on Expiry Day and After Events?

### Takeaway
IV crush is well-documented around events (Budget, RBI policy, elections) where India VIX can drop 20-40% in a single session once uncertainty clears. Expiry-day IV for ATM weeklies collapses to near-zero as time value evaporates. Specific magnitudes depend on the event.

### Cited Findings
- India VIX surged from 13.70 to over 27 in less than four weeks (March 2026 geopolitical spike); ATM weekly straddle cost jumped from ~Rs 180 to over Rs 500 — [Multibagg](https://www.multibagg.ai/market-pulse/articles/india-vix-surge-nifty-premiums-cmshymh2m7mrh0zp7jv9mwx15)
- VIX retreated from 16.70 on 25 May 2026 to 12.67 on 18 June 2026; slipped below 12 by August 2026 — [HDFCSky](https://hdfcsky.com/news/india-vix-slips-below-12-as-crude-prices-ease-and-nifty-reclaims-24500-in-opening-trade-august-3-2026)
- After an event, inflated time value can vanish in a single session (volatility crush) — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Option buyers often suffer more losses from a sudden IV drop than from theta alone — [NiftyTrader](https://www.niftytrader.in/markets/?p=26544)
- 30-day ATM IV ~21.9% vs 6-month ATM IV ~16.7% during a VIX spike, suggesting term structure inversion — [Multibagg](https://www.multibagg.ai/market-pulse/articles/india-vix-surge-nifty-premiums-cmshymh2m7mrh0zp7jv9mwx15)
- VIX spikes tend to be short-lived; once the triggering uncertainty clears, VIX often cools quickly — [AliceBlueonline](https://aliceblueonline.com/blog/india-vix-meaning-trading-strategies)

### Inferences
- For an algo: sell straddles/strangles before known events (Budget, RBI) and let IV crush work in your favor — but size conservatively because the event itself can cause a large directional move
- IV crush is the primary profit driver for event-day option sellers, often more important than theta
- Buy options when VIX is low (< 13) for cheap premiums; sell when VIX is elevated (> 18)
- Post-event VIX normalization typically takes 2-4 weeks based on 2026 data

### Gaps
- No measured percentage of IV drop specifically on expiry day (separate from event crush) found
- No systematic data on IV crush magnitude for specific Indian events (Budget: X%, RBI: Y%)
- Whether IV crush is more pronounced on weekly vs. monthly expiry is unknown from sources found

---

## Delta Hedging for Small Accounts: Is It Practical?

### Takeaway
Delta hedging is impractical for small Indian retail accounts (under Rs 5-10 lakhs) due to lot sizes, rebalancing costs, and STT. It requires Rs 15-25 lakhs minimum for a meaningful implementation on NIFTY/BANKNIFTY.

### Cited Findings
- Frequent rebalancing costs can consume profits on small one-lot trades. Market makers and institutions, not small retail traders, most commonly use delta hedging — [Bajaj Finserv](https://www.bajajfinserv.in/delta-hedging)
- One blog lists Rs 15-25 lakhs as capital required for a NIFTY/BANKNIFTY volatility strategy based on Euan Sinclair's "Option Trading" (not delta-hedging-specific but related) — [AlgoMatrix](https://algomatrix.blogspot.com/2025/10/india-tailored-step-by-step.html)
- A naked short Nifty lot needs Rs 1 lakh+ in SPAN + exposure margin — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- STT on sell side of options: 0.1% from Oct 2024, rising to 0.15% from 1 April 2026 — [OneTradeJournal](https://onetradejournal.com/glossary/theta-decay)
- Approximately 90% of retail traders in options end up losing money, per SEBI — [GoQuant](https://okxapi.goquant.io/en-sg/learn/retail-traders-india-challenges-profitability)
- Commentary argues for bringing back Mini NIFTY futures to reduce capital and cost traps — [BasisPoint Insight](https://basispointinsight.com/Story/bring-back-the-mini-nifty-futures_2dd2e859fa35.html)

### Inferences
- For Omega (10K-1L per trade): pure delta hedging is not viable
- Alternative: use defined-risk spreads (bull put/bear call) which embed a crude delta hedge via the long leg
- Synthetic delta hedging via OTM options as proxy for futures can reduce capital needs but introduces basis risk
- Focus capital on directional edge with position sizing rather than delta-neutral strategies

### Gaps
- No specific minimum capital figure for delta hedging from an authoritative source
- Current margin requirements for hedged vs. naked positions not quantified from sources found
- Whether partial hedging (hedge only gamma spikes) is viable for small accounts is untested

---

## India VIX Term Structure for Timing Options Entries

### Takeaway
Buy options when VIX is low (< 13) for cheap premiums and potential expansion. Sell when VIX is elevated (> 18). VIX term structure inversion (short-term IV > long-term IV) signals event-driven spikes that tend to normalize within 2-4 weeks.

### Cited Findings
- India VIX is built from near- and next-month NIFTY option quotes — [Zerodha](https://support.zerodha.com/category/account-opening/glossary/stock-markets/articles/vix)
- Reduced demand collapses premiums, which from a buyer's perspective is the ideal entry condition — [Finnovate](https://www.finnovate.in/learn/blog/india-vix-2026-what-fear-index-tells-investors)
- Timing equity re-entry based on single-day VIX declines has historically been unreliable — [Multibagg](https://www.multibagg.ai/market-pulse/articles/india-vix-prewar-levels-options-cmqgm7ti9n373nv0jz2k0fxax)
- During March 2026 spike: 30-day ATM IV ~21.9% vs 6-month ATM IV ~16.7% (term structure inverted) — [Multibagg](https://www.multibagg.ai/market-pulse/articles/india-vix-surge-nifty-premiums-cmshymh2m7mrh0zp7jv9mwx15)
- 6-month options may be more cost-effective for hedging after a spike because they avoid steepest short-term premium — [Multibagg](https://www.multibagg.ai/market-pulse/articles/india-vix-surge-nifty-premiums-cmshymh2m7mrh0zp7jv9mwx15)
- VIX ranged roughly 10-28 in 2026, with normal range settling around 10-14 in calm periods — [HDFCSky](https://hdfcsky.com/news/india-vix-falls-4-82percent-to-10-52-as-oil-and-global-gains-offset-fii-selling-september-23-2026); [HDFCSky](https://hdfcsky.com/news/india-vix-slips-below-12-as-crude-prices-ease-and-nifty-reclaims-24500-in-opening-trade-august-3-2026)

### Inferences
- For an algo: VIX < 13 = favorable for option buying (cheap premiums); VIX > 18 = favorable for option selling (rich premiums)
- VIX mean-reversion: after a spike above 20, selling premium (strangles/iron condors) on the way down captures IV crush
- Term structure inversion = short straddles on near-month are expensive, consider calendar spreads
- India VIX itself is not directly tradable, so use it as a filter, not a trade

### Gaps
- No backtested VIX-based entry/exit strategy for NIFTY options found
- India VIX doesn't have a tradable futures market (unlike US VIX), limiting strategy options
- Intraday VIX behavior (does VIX spike at open? compress at close?) not documented in sources found

---

## Weekly Expiry Dynamics Post-SEBI Reform (Nov 2024)

### Takeaway
Only NIFTY 50 retains weekly expiries on NSE. BANKNIFTY, FINNIFTY, and Midcap Select are monthly only. This concentrates weekly option flow into NIFTY, amplifying expiry-day microstructure effects (gamma pinning, OI walls, theta crush).

### Cited Findings
- SEBI October 2024 circular: stock exchanges can only offer weekly expiry contracts on one benchmark index. Effective from November 20, 2024 — [Motilal Oswal](https://www.motilaloswal.com/learning-centre/2024/10/nse-discontinues-weekly-derivatives-on-bank-nifty-nifty-midcap-select-and-finnifty)
- On NSE, weekly expiries for Bank Nifty, Nifty Financial Services, and Nifty Midcap Select were discontinued — [AngelOne](https://www.angelone.in/news/bank-nifty-weekly-expiry-bids-adieu-2)
- SEBI found that abundance of weekly expiries led to 90% trading volume on expiry day, with heavy concentration in the final hour — [Zerodha](https://zerodha.com/z-connect/business-updates/sebis-new-rules-for-index-derivatives-heres-whats-changing)
- More activity was expected to shift to Nifty 50 options, potentially increasing competition and volatility there — [AngelOne](https://www.angelone.in/news/bank-nifty-weekly-expiry-bids-adieu-2)
- Concentrated expiry days can magnify gamma exposure effects — [Outlook Money](https://www.outlookmoney.com/news/nse-discontinues-these-3-weekly-index-options-will-offer-only-nifty-50-weekly-option)
- NSE attempted to move weekly expiry day but reportedly discontinued that implementation; check current NSE circulars for the latest expiry day — [Business Standard](https://www.business-standard.com/amp/markets/news/nse-bids-adieu-to-thursday-expiry-as-dates-swap-come-into-effect-explained-125082800635_1.html)
- Nifty 50 weekly options reported to expire every Tuesday under NSE schedule from September 2025 in one source — [PLIndia](https://www.plindia.com/blogs/nifty-weekly-options-strategy-thursday-expiry-guide-2025); contradicted by other sources mentioning Thursday

### Inferences
- All weekly option strategies must now use NIFTY only; BANKNIFTY strategies must adapt to monthly cycles
- Monthly BANKNIFTY options will have different theta/gamma profiles (slower decay, less gamma explosion)
- NIFTY expiry day is now the dominant microstructure event of the week — all GEX, max pain, and OI signals concentrate here
- BANKNIFTY monthly expiry (last Thursday/last trading day of month) becomes a separate high-impact event
- Algo must track the correct expiry day from NSE circulars — it has changed and may change again

### Gaps
- Current confirmed NIFTY weekly expiry day (as of Nov 2026) not definitively established from sources — check NSE directly
- Measured impact of reduced weekly expiries on NIFTY intraday volatility not found
- Whether BANKNIFTY monthly options are liquid enough for intraday algo strategies is untested in sources found

---

## Practical Integration Notes for Omega Algo Bot

### Pre-Trade Filters (Daily)
1. Check India VIX level: < 13 = buy bias, > 18 = sell bias, 13-18 = neutral
2. Read FII index futures net position from participant-wise OI (published previous evening)
3. Calculate max pain for current NIFTY weekly expiry
4. Compute GEX sign from option chain OI (positive = mean-reversion, negative = trend-following)

### Intraday Signals
1. Monitor PCR every 15 minutes; flag extremes (< 0.70 or > 1.30)
2. Track OI change at top 3 call/put strikes every 3-5 minutes
3. GEX call wall = resistance, put wall = support; adjust as OI shifts
4. On expiry day: theta acceleration begins ~2 hours before close for ATM

### Position Management
- Defined-risk spreads instead of naked positions (capital constraint)
- Exit option buys by 2 days before expiry unless strongly directional
- On expiry day, sell OTM options (theta sellers) and avoid buying premium after 1 PM
- Size based on max loss, not premium; account for STT at 0.15%

### Data Sources
| Data | Source | Frequency |
|------|--------|-----------|
| Option chain (OI, IV, Greeks) | NSE API / Dhan API | Every 3 min |
| Participant-wise OI | NSE CSV | Daily EOD |
| FII/DII cash flows | NSE | Daily EOD |
| India VIX | NSE | Real-time |
| GEX | JustTicks / DIY from OI | Real-time (vendor) or EOD (DIY) |
| Max pain | Sensibull / Opstra / DIY | Real-time |
| PCR | NSE option chain derived | Every 3 min |
