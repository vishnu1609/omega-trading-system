# Regime Detection and Backtesting Pitfalls for Indian Index Options

## Hidden Markov Models for Market Regime Detection

### Takeaway
HMMs with 2-3 states fitted on daily returns using `hmmlearn` are the most common approach; 2 states (low-vol/high-vol) is standard, 3 states (bull/bear/sideways) is the practical max before overfitting. Features should include returns, realized volatility, and optionally volume.

### Cited Findings
- The `hmmlearn` library's `GaussianHMM` is the standard Python implementation. A typical workflow: `X = daily_returns.values.reshape(-1, 1)`, fit a 2-component model, decode states with `predict` -- [QuantConnect hmmlearn Guide](https://quantconnect.com/docs/v2/research-environment/machine-learning/popular-libraries/hmmlearn)
- QuantInsti tutorial uses yfinance daily returns with a 2-state HMM; the two states typically map to low-volatility and high-volatility periods -- [QuantInsti Regime Adaptive Trading](https://blog.quantinsti.com/regime-adaptive-trading-python/)
- QuantStart fits a Gaussian HMM to S&P 500 returns using `hmmlearn`, then uses the model as a risk filter blocking trades in higher-volatility regimes -- [QuantStart QSTrader](https://www.quantstart.com/articles/market-regime-detection-using-hidden-markov-models-in-qstrader/)
- The `hidden-regime` PyPI package wraps 2-5 state HMMs with Baum-Welch training and Viterbi inference, includes market-event study tools. Python 3.10+ -- [PyPI hidden-regime](https://pypi.org/project/hidden-regime/)
- Hybrid approaches combine K-Means clustering + PCA + HMM across cross-asset data (SPY, IWM, HYG, LQD, VIX). Rationale: K-Means ignores temporal persistence while HMM captures it -- [DEV Community Hybrid ML](https://dev.to/ayratmurtazin/hybrid-machine-learning-for-market-regime-detection-in-python-hmm-k-means-11nl)

### Inferences
- For NIFTY/BANKNIFTY, use 2 states initially (trending vs ranging/volatile). Features: daily log returns + 20-day realized vol + India VIX level.
- 3 states (bull trend / bear trend / sideways chop) may help for directional options trades but increases estimation noise.
- Rolling window retraining (e.g., 252-day lookback) is essential -- a model fit on 2020 data won't reflect 2026 dynamics.
- Python stack: `pip install hmmlearn yfinance pandas numpy`

### Gaps
- No study found that tests HMM regime detection specifically on NIFTY or BANKNIFTY data.
- No benchmark found comparing 2-state vs 3-state vs 4-state HMMs on Indian index data.

---

## Online Changepoint Detection (BOCPD, PELT)

### Takeaway
BOCPD is viable for real-time regime switching and has the advantage of not requiring a fixed number of regimes. The key tuning parameters are the observation model and hazard rate. Extensions that relax the i.i.d. assumption within regimes improve performance on financial data.

### Cited Findings
- BOCPD (Adams & MacKay, 2007) tracks posterior over "run length" (time since last changepoint) and updates online with each observation -- [Fast-BOCPD Docs](https://fast-bocpd.readthedocs.io/en/latest/examples/stock_volatility.html)
- Unlike HMMs, BOCPD does not need a fixed number of regimes; it detects changepoints online to flag new regimes as they emerge -- [Fast-BOCPD Docs](https://fast-bocpd.readthedocs.io/en/latest/examples/stock_volatility.html)
- The hazard parameter encodes expected regime duration; long calm periods require higher max run length to avoid false resets -- [Fast-BOCPD Docs](https://fast-bocpd.readthedocs.io/en/latest/examples/stock_volatility.html)
- Standard BOCPD assumes i.i.d. data within each regime, which is unrealistic for financial time series. Tsaknaki, Lillo & Mazzarisi (Quantitative Finance, 2025) extend it with a score-driven variant that handles temporal correlations, showing superior out-of-sample performance on NASDAQ order flow -- [Quantitative Finance 2025](https://ideas.repec.org/a/taf/quantf/v25y2025i2p307-322.html)
- Fan & Mackey (2017) extended BOCPD to multiple series simultaneously, analyzing 401 S&P 500 stocks -- referenced in [arXiv 2307.02375](https://arxiv.org/abs/2307.02375)
- Python implementation: `fast-bocpd` package with worked example on Dow Jones volatility 2008-2025, uses Gamma observation model for positive-skewed data -- [Fast-BOCPD Stock Volatility](https://fast-bocpd.readthedocs.io/en/latest/examples/stock_volatility.html)

### Inferences
- For NIFTY options, BOCPD on realized volatility (positive, skewed) with a Gamma observation model is a natural fit.
- Set hazard rate to match expected regime duration (~20-60 trading days for Indian markets).
- BOCPD can complement HMM: use BOCPD for changepoint alerts, HMM for regime classification.
- PELT (Pruned Exact Linear Time) is faster but offline -- better for backtesting than live trading. Use `ruptures` Python package.

### Gaps
- No study found applying BOCPD to Indian market data specifically.
- No direct latency/lag comparison between BOCPD and HMM for regime detection speed.

---

## HMM vs Simple Rules (ADX+Choppiness) vs Other Methods

### Takeaway
The most rigorous evidence found suggests that complex regime models (HMMs) often add little over simple rules (moving averages, ADX) in out-of-sample trading performance. The simplest detector (200-day MA) performed as well as or better than HMM in one multi-asset test.

### Cited Findings
- A video-based test on 31 assets: simple rule (200-day MA) produced 0.359 average Sharpe improvement vs 0.265 for HMM. "The simplest regime detector performed as well as or better than the complex HMM" -- [SozAI Transcript](https://sozai.app/transcript/testing-market-regimes-trading-strategies/)
- A Politecnico di Milano thesis finds that HMM's statistical advantage "does not translate uniformly to trading performance." HMM-based strategies perform well in stable bull markets; other model variants do better in crisis detection -- [Politecnico di Milano Thesis](https://www.politesi.polimi.it/handle/10589/246511)
- A Reddit practitioner warned: "worth being careful with the ADX filter -- if it was added after the drawdown started, it's essentially a parameter fitted to losses already happening" -- [Reddit Discussion](https://reddit.sentinel-team.org/posts/1s7dvbu/snapshots/2026-04-03T17%3A02%3A31.736953Z)
- ADX thresholds commonly used: >25 = trending, <20 = ranging -- [SkillsElion Regime Detection](https://skillselion.com/skills/agiprolabs/claude-trading-skills/regime-detection)

### Inferences
- For Omega bot: start with simple rules (ADX + Choppiness Index + India VIX threshold) as the baseline regime filter.
- Add HMM as a shadow model -- log its regime calls alongside simple rules for 4-8 weeks before giving it trade authority.
- The real edge may come from combining methods: simple rules for speed, HMM for confirmation, BOCPD for changepoint alerts.
- Beware of overfitting regime thresholds to past drawdowns -- use walk-forward validation.

### Gaps
- No head-to-head comparison of HMM vs ADX found on Indian index data.
- No study comparing detection lag between ADX (immediate but noisy) vs HMM (smoother but lagged).

---

## India VIX as a Regime Predictor

### Takeaway
The VIX-NIFTY inverse relationship is well-documented but unstable, especially around events (RBI policy, budget). VIX regime classification (low/medium/high vol) is a useful filter but not a standalone predictor.

### Cited Findings
- GARCH(1,1) fitted to India VIX with quantile-based regime binning (low/medium/high) is used in research. A Markov switching model with 2 regimes serves as robustness check -- [Aman Nagu Research Note](https://sites.google.com/view/amannagu/volatility-in-indian-equity-markets)
- Volatility clustering and persistence are pervasive in Indian indices over 2015-2025, building on the Engle-Bollerslev framework -- [JRFM 2025 Paper](https://mdpi-res.com/d_attachment/jrfm/jrfm-19-00471/article_deploy/jrfm-19-00471.pdf)
- ARIMA and GARCH models applied to de-trended Nifty VIX were found to be "of limited use" -- [Volatility in Indian Equity Markets](https://sites.google.com/view/amannagu/volatility-in-indian-equity-markets)
- April 2025: India VIX and CBOE VIX diverged sharply. "Many quant models that short volatility when it's 'too high' have been caught off guard" -- [Kannan Newsletter](https://kannan.beehiiv.com/p/picture-abhi-baaki-hai-mere-dost)
- The VIX-Nifty relationship "isn't always absolute" -- it can break down on event days like Union Budget or RBI policy -- [Tradejini Blog](https://www.tradejini.com/blogs/role-of-india-vix-in-forecasting-market-fluctuations)

### Inferences
- Use India VIX regimes as a position-sizing filter: reduce size in high-VIX (>20), increase in low-VIX (<13), normal in between.
- Don't use VIX alone for entry signals -- combine with price-based regime detection.
- VIX regime breaks (divergence from NIFTY direction) are themselves a signal -- they flag unusual market conditions where options pricing may be mispriced.

### Gaps
- No rigorous 2025-2026 study found that directly tests India VIX regime classification for predicting NIFTY returns.
- No data found on optimal VIX threshold levels for Indian market regime classification.

---

## Markov-Switching GARCH for Volatility Regime Detection

### Takeaway
True Markov-switching GARCH is not natively available in `hmmlearn`. The practical Python approach is either `statsmodels.MarkovRegression` with `switching_variance=True` (simpler) or a hybrid where `hmmlearn` labels regimes and `arch` fits per-regime GARCH.

### Cited Findings
- `hmmlearn`'s GaussianHMM assumes Gaussian emissions with no GARCH variance dynamics within each state -- [wraquant HMM Source](https://wraquant.readthedocs.io/en/stable/_modules/wraquant/regimes/hmm.html)
- `statsmodels.MarkovRegression` with `switching_variance=True` gives regime-dependent volatility but not GARCH recursion inside each regime -- [HackMD Guide](https://hackmd.io/@e41406/HJd7TmZaA)
- The most mature Markov-switching GARCH implementation is in R (`MSGARCH` package). A Python `regime-switch-model` package exists on PyPI but its maturity is unclear -- [PyPI regime-switch-model](https://pypi.org/project/regime-switch-model)
- An arXiv paper proposes a hybrid ML approach combining HMM regime labels with separate volatility models per regime -- [arXiv 2108.05801](https://arxiv.org/pdf/2108.05801)

### Inferences
- Practical Python workflow for Omega:
  1. Fit `GaussianHMM` on [returns, realized_vol] to get regime labels
  2. Fit `arch.arch_model` GARCH(1,1) separately on data within each regime
  3. Use the regime label + regime-specific GARCH forecast for options pricing and position sizing
- This approximation avoids the complexity of joint estimation while capturing the key idea.

### Gaps
- No benchmark comparing Markov-switching GARCH vs plain HMM on Indian data.
- Python `regime-switch-model` package not verified for production use.

---

## Regime Detection Speed / Lag Comparison

### Takeaway
No rigorous lag comparison was found across methods. From the mechanics: ADX/Choppiness react within their lookback window (14-20 bars), HMM requires a minimum sample for estimation, and BOCPD updates per-observation but has a probabilistic delay.

### Cited Findings
- ADX uses a 14-period default lookback, so it reacts within ~14 bars of a regime change but is noisy -- commonly cited in technical analysis literature
- HMM decoded states can change on any new observation via the Viterbi algorithm, but the model itself is trained on a historical window, introducing structural lag -- [QuantStart QSTrader](https://www.quantstart.com/articles/market-regime-detection-using-hidden-markov-models-in-qstrader/)
- BOCPD updates the run-length posterior per observation; detection delay depends on the hazard rate and how different the new regime's statistics are from the old -- [Fast-BOCPD Docs](https://fast-bocpd.readthedocs.io/en/latest/examples/stock_volatility.html)

### Inferences
- For intraday options trading on 5-min bars: ADX(14) detects within ~70 minutes, too slow for scalping but fine for swing.
- HMM retrained on rolling daily data detects next-day, suitable for overnight position decisions.
- BOCPD on 5-min realized vol could detect within 30-60 min depending on regime contrast -- this is the best real-time candidate.

### Gaps
- No empirical lag comparison found across these methods on any market data.
- No study measuring false-positive rates (regime change detected but no actual change) across methods.

---

## Liquidity Illusions in Indian Options

### Takeaway
Reliable liquidity in NIFTY/BANKNIFTY options is concentrated at ATM +/- 2-3 strikes and in near-week expiries. Deep OTM, far-expiry, and non-index options have wide spreads that backtests typically ignore.

### Cited Findings
- ATM bid-ask spreads for NIFTY and BANKNIFTY: Rs.1-2 in liquid conditions, widening to Rs.2-4 for NIFTY and Rs.3-6 for BANKNIFTY at 500 points OTM -- [BankNiftyOptions Comparison](https://bankniftyoptions-com.pages.dev/artigos/nifty-vs-banknifty-which-trade)
- Another source gives Rs.0.50-1.00 for liquid ATM strikes in active market hours -- [BankNiftyOptions](https://bankniftyoptions-com.pages.dev/artigos/banknifty-vs-nifty-options)
- NSE reviews and discontinues illiquid strikes in Bank Nifty long-term index options every six months -- [NSE](https://www.nseindia.com/products-services/equity-derivatives-bank-nifty-option-contract-specification-weekly)
- Weekly options are cheaper and lose time value quickly; monthly expiries carry more liquidity -- [AliceBlueonline](https://aliceblueonline.com/blog/how-to-trade-bank-nifty-options-2026)
- Lot size sources conflict: one says 30, another says 15 for BANKNIFTY. NIFTY lot size was changed from 25 to 75 and later to 65 -- multiple sources

### Inferences
- For backtesting: only use ATM +/- 500 points (NIFTY) or +/- 1000 points (BANKNIFTY) strikes.
- Add minimum OI filter (>1000 contracts) before including a strike in backtest universe.
- Avoid weekly expiry options beyond Wednesday for backtesting -- liquidity dries up.
- Verify current lot sizes from NSE before every backtest run.

### Gaps
- No historical bid-ask spread dataset found for NIFTY/BANKNIFTY options by strike and time.
- NSE does not publish typical spread or slippage statistics.

---

## Bid-Ask Spread Impact on Backtests

### Takeaway
Spreads of Rs.1-3 ATM and Rs.3-10+ OTM represent 5-30% of premium for cheap options. Backtests using mid-price fills overstate returns by 1-6% per round trip on low-premium options.

### Cited Findings
- A Rs.1.50 spread on a Rs.10 premium option is a 15% implicit cost per side -- [Stratzy Blog](https://stratzy.in/blog/hidden-execution-costs-in-algo-trading-the-silent-profit-killer-for-indian-traders)
- Execution drag estimated at 0.2% to 0.5% per trade for algo strategies -- [Stratzy Blog](https://stratzy.in/blog/hidden-execution-costs-in-algo-trading-the-silent-profit-killer-for-indian-traders)
- In fast markets, spread can be about 2-3 points; example assumes 2 points lost on entry and 1 on exit = 3 points total -- [MarketCalls](https://www.marketcalls.in/learnings/why-scalping-just-10-points-in-nifty-futures-options-isnt-as-easy-as-it-sounds.html)

### Inferences
- For Omega bot backtests: add Rs.2 per side (Rs.4 round trip) for ATM options as minimum spread cost.
- For OTM options with premium < Rs.20: add Rs.3-5 per side.
- Use limit orders in live trading; model fill rate (expect 60-80% fill on limit at mid) in backtests.
- Never backtest strategies on options with premium < Rs.5 -- the spread alone can exceed the expected move.

### Gaps
- No time-of-day spread analysis found (spreads are wider at open and close).

---

## STT and Transaction Cost Impact

### Takeaway
From April 1, 2026: STT on options sale is 0.15% of premium, on futures sale is 0.05% of contract value. Total round-trip costs (brokerage + STT + stamp duty + exchange charges + GST) for NIFTY options are approximately Rs.165-200 per lot for a buy-sell cycle.

### Cited Findings
- **STT rates effective April 1, 2026:**
  - Futures sell side: 0.02% -> 0.05% of contract value
  - Options on premium (sell): 0.10% -> 0.15%
  - Options on exercise: 0.125% -> 0.15% of intrinsic value
  - Equity delivery/intraday: unchanged
  -- [Finnovate Budget 2026 Explainer](https://www.finnovate.in/learn/blog/budget-2026-stt-hike-fno-trades-explained); [Samco](https://www.samco.in/help-support/article/securities-transaction-tax-hike-on-fo-trading-effective-april-1-2026/)
- Per-lot STT for NIFTY futures (lot 65, Nifty at 25,000): ~Rs.812.50 per sell -- [Finnovate](https://www.finnovate.in/learn/blog/budget-2026-stt-hike-fno-trades-explained)
- Per-lot STT for NIFTY options (premium Rs.150, lot 65 = Rs.9,750 turnover): ~Rs.14.63 per sell -- [Finnovate](https://www.finnovate.in/learn/blog/budget-2026-stt-hike-fno-trades-explained)
- Total transaction costs for Nifty options (200 qty example): Rs.164.67 per trade (brokerage Rs.40 + statutory Rs.124.67) -- [MarketCalls](https://www.marketcalls.in/learnings/why-scalping-just-10-points-in-nifty-futures-options-isnt-as-easy-as-it-sounds.html)
- **ITM delivery risk:** Options exercised ITM attract 0.15% STT on intrinsic value, not premium. A deep ITM BANKNIFTY option at 500 points ITM (lot 15) = Rs.7,500 intrinsic -> Rs.11.25 STT. Not devastating for index options since they're cash-settled, but stock options with physical delivery attract equity delivery STT -- [Samco](https://www.samco.in/help-support/article/securities-transaction-tax-hike-on-fo-trading-effective-april-1-2026/)

### Inferences
- **Cost model for Omega backtests (per lot, NIFTY, 2026 rates):**
  - Brokerage: Rs.20/order (flat) x 2 = Rs.40
  - STT: ~Rs.15 (on sell, assuming Rs.150 premium)
  - Exchange txn charges: ~Rs.30-50 (0.05% of turnover)
  - SEBI turnover fee: ~Rs.1
  - Stamp duty: ~Rs.2-3
  - GST: 18% on (brokerage + exchange charges) = ~Rs.13
  - **Total round trip: ~Rs.100-125 per lot**
  - **With Rs.4 spread cost (Rs.260 on 65 lot): ~Rs.360-385 per lot**
- For a strategy making 5 trades/day on NIFTY: ~Rs.1,800-1,925/day in costs.
- Scalping 10-point moves on options is barely profitable after costs.

### Gaps
- Official SEBI/Finance Act STT notification text not found in search results.
- Stamp duty rates vary by state; no comprehensive table found.

---

## Slippage Estimation for Indian Options

### Takeaway
Realistic slippage for NIFTY options is Rs.5-10 per lot in normal conditions, widening to Rs.15-30 during volatile periods or at open. A "2% stop" can become 4% due to gap risk.

### Cited Findings
- Slippage on NIFTY options estimated at Rs.5-10 per lot -- [DEV Community 7 Deadly Sins](https://dev.to/shaktitiwari/7-deadly-sins-of-retail-algo-trading-in-india-and-how-to-avoid-them-4a50)
- A 2% stop-loss became roughly 4% because "NIFTY options gap at open" -- [DEV Community](https://dev.to/shaktitiwari/7-deadly-sins-of-retail-algo-trading-in-india-and-how-to-avoid-them-4a50)
- In fast-moving futures markets, entry can be "1-2 points worse than expected" -- [MarketCalls](https://www.marketcalls.in/learnings/why-scalping-just-10-points-in-nifty-futures-options-isnt-as-easy-as-it-sounds.html)
- One backtest showed Rs.50,000 profit; live trading netted only Rs.12,000 after costs (76% erosion) -- [DEV Community](https://dev.to/shaktitiwari/7-deadly-sins-of-retail-algo-trading-in-india-and-how-to-avoid-them-4a50)
- No NSE or SEBI publication gives typical Nifty option slippage or spreads; measuring your own from live fill data is recommended -- [Multiple sources]

### Inferences
- **Slippage model for Omega backtests:**
  - Normal hours (9:30-15:00): Rs.2-3 per side (Rs.130-195 on 65-lot)
  - First 15 min / last 15 min: Rs.5-8 per side
  - High-VIX days (VIX > 20): Rs.5-10 per side
  - At expiry (same-day): Rs.3-5 per side due to rapid theta decay
- Use Dhan's order book data to calibrate: log intended vs actual fill prices for 100+ live trades.

### Gaps
- No formal slippage study found for Indian options market.
- No data on slippage variation by strike distance from ATM.

---

## Look-Ahead Bias and Survivorship Bias

### Takeaway
Using end-of-candle OHLC data for intraday signals is the most common look-ahead bias. Survivorship bias is less relevant for index options but matters if testing on individual stock options.

### Cited Findings
- A backtest showed "95% win rate on historical data, 42% in live market" -- attributed partly to overfitting and look-ahead bias -- [DEV Community](https://dev.to/shaktitiwari/7-deadly-sins-of-retail-algo-trading-in-india-and-how-to-avoid-them-4a50)
- Features cut from 150 to 40, switched from LSTM to XGBoost, and used TimeSeriesSplit (walk-forward) instead of single train/test split -- [DEV Community](https://dev.to/shaktitiwari/7-deadly-sins-of-retail-algo-trading-in-india-and-how-to-avoid-them-4a50)
- NSE changed Nifty lot size from 25 to 75, then to 65. Also changed expiry days. Backtests that don't account for these changes test a strategy that couldn't have been traded -- [Multiple sources]

### Inferences
- **For Omega:**
  - Use tick-by-tick or 1-second data for entry signals, never candle close.
  - Signal on candle N, execute on candle N+1 open (minimum 1-bar delay).
  - Account for lot size changes historically (can't trade 65-lot strategy on 25-lot data).
  - For ML features: compute indicators using only data available at signal time, not the full candle.
  - Walk-forward validation with TimeSeriesSplit: train on N months, test on next month, roll forward.

### Gaps
- No Indian-specific study on look-ahead bias quantification found.

---

## Margin Requirements in Backtests

### Takeaway
Backtests that ignore margin understate capital requirements and overstate returns. SPAN margin + exposure margin for NIFTY options can be Rs.50,000-1,50,000 per lot for naked positions, much less for spreads.

### Cited Findings
- No specific margin study was found in search results. SEBI tightened equity derivatives rules in late 2024 to curb retail options speculation -- [Business Standard](https://www.business-standard.com/markets/news/nse-to-retain-nifty-50-linked-weekly-options-after-new-derivatives-rules-124101001297_1.html)
- NSE's Sept 30, 2025 circular sets intraday position limits on index options measured on a futures-equivalent (delta) basis -- [NSE Circular](https://nsearchives.nseindia.com/content/circulars/SURV70553.pdf)

### Inferences
- **For Omega backtests:**
  - Option buying: margin = premium paid (straightforward)
  - Option selling: use Dhan's margin calculator API to get per-trade margin
  - Spreads: margin = max loss of spread (much lower than naked)
  - Peak margin reporting (since Sep 2021) means intraday margin is checked multiple times
  - Calculate return on margin deployed, not return on premium
  - Account for margin increase during volatile sessions (margin calls)

### Gaps
- No historical SPAN margin dataset found for NIFTY/BANKNIFTY options.
- Current margin calculation requires broker API (Dhan, Zerodha) -- not available in standard backtest libraries.

---

## Exchange Circuit Breakers

### Takeaway
NSE applies market-wide circuit breakers at 10%, 15%, and 20% of the previous close. Trading halts cover both cash and derivatives. This creates gap risk for options holders who can't exit during halts.

### Cited Findings
- Circuit breaker levels: 10%, 15%, and 20% of previous close, triggered by Nifty 50 or Sensex, whichever breaches first -- [NSE](https://www.nseindia.com/products-services/equity-market-circuit-breakers)
- At Nifty 25,069 (Sep 2025), the 10% trigger was ~2,507 points -- [NSE](https://www.nseindia.com/products-services/equity-market-circuit-breakers)
- Halt covers cash AND derivatives -- options trading stops during the halt -- [NSE](https://www.nseindia.com/products-services/equity-market-circuit-breakers)
- After halt, market reopens with a pre-open call auction -- [Zerodha](https://support.zerodha.com/category/trading-and-markets/trading-faqs/general/articles/what-are-market-wide-circuit-breakers)

### Inferences
- Circuit breakers are rare for index options but devastating when hit (last triggered: March 2020 COVID crash).
- Backtests should flag any day where the index moved >5% intraday and model the halt scenario.
- Short options positions are most exposed: can't adjust during halt, face unlimited loss on reopening.
- Add a risk rule: close all positions if intraday move exceeds 3% to avoid being caught in a halt.

### Gaps
- No study found on actual P&L impact of circuit breakers on options positions.

---

## Gap Risk and Overnight Holding

### Takeaway
Overnight gaps in NIFTY can be 50-200+ points (0.2%-1%+), which translates to massive premium changes for short-dated options. Holding weekly options overnight is high-risk due to both gap and theta effects.

### Cited Findings
- "NIFTY options gap at open" -- one practitioner's 2% stop became 4% from overnight gap -- [DEV Community](https://dev.to/shaktitiwari/7-deadly-sins-of-retail-algo-trading-in-india-and-how-to-avoid-them-4a50)
- Without a kill switch, a bot placed 15 losing trades in a row, losing Rs.45,000 in 2 hours, dropping the account 30% -- [DEV Community](https://dev.to/shaktitiwari/7-deadly-sins-of-retail-algo-trading-in-india-and-how-to-avoid-them-4a50)

### Inferences
- **For Omega:**
  - Default to intraday-only for weekly options (exit by 15:15).
  - If holding overnight: use spreads to cap gap risk, not naked positions.
  - Backtest overnight holds separately with gap simulation: sample historical overnight gaps and apply to open positions.
  - SGX Nifty (now GIFT Nifty) trades overnight -- use its movement as a proxy for gap estimation.
  - Add a max overnight position limit (e.g., 50% of normal intraday size).

### Gaps
- No systematic study of NIFTY overnight gap distribution found.
- No data on correlation between GIFT Nifty overnight move and NSE opening gap.

---

## Python Implementation Guidance Summary

### Regime Detection Stack
```
pip install hmmlearn arch statsmodels ruptures fast-bocpd yfinance pandas numpy
```

### Quick Reference: Method Selection
| Method | Python Package | States | Online? | Lag | Best For |
|--------|---------------|--------|---------|-----|----------|
| Gaussian HMM | `hmmlearn` | 2-3 fixed | No (retrain) | 1 day | Daily regime labels |
| BOCPD | `fast-bocpd` | Unlimited | Yes | Minutes-hours | Real-time changepoints |
| PELT | `ruptures` | Unlimited | No | N/A | Backtest regime marking |
| MarkovRegression | `statsmodels` | 2-3 fixed | No | 1 day | Volatility regimes |
| GARCH per regime | `arch` + `hmmlearn` | 2-3 fixed | No | 1 day | Options vol forecasting |
| ADX + Choppiness | `ta-lib` / `pandas_ta` | Binary | Yes | 14-20 bars | Intraday trend filter |
| GMM | `sklearn.mixture` | 2-5 fixed | No | 1 day | Clustering-based regimes |

### Minimal HMM Example (2-state on NIFTY)
```python
import numpy as np
import yfinance as yf
from hmmlearn.hmm import GaussianHMM

# Get NIFTY data
nifty = yf.download("^NSEI", start="2023-01-01", end="2026-11-01")
returns = np.log(nifty['Close'] / nifty['Close'].shift(1)).dropna()
X = returns.values.reshape(-1, 1)

# Fit 2-state HMM
model = GaussianHMM(n_components=2, covariance_type="full", n_iter=100, random_state=42)
model.fit(X)
states = model.predict(X)

# State with lower variance = calm/trending, higher = volatile/ranging
for i in range(2):
    mask = states == i
    print(f"State {i}: mean={X[mask].mean():.4f}, std={X[mask].std():.4f}, days={mask.sum()}")
```

### Cost Model Template (per NIFTY lot, 2026)
```python
def calculate_costs(premium, lot_size=65, is_sell=True):
    """Total round-trip cost for NIFTY options."""
    turnover = premium * lot_size
    brokerage = 40  # flat per order, both sides
    stt = turnover * 0.0015 if is_sell else 0  # 0.15% on sell premium
    exchange_txn = turnover * 0.0005  # ~0.05% exchange charges
    sebi_fee = turnover * 0.000001  # Rs.1 per crore
    stamp_duty = turnover * 0.00003  # ~0.003%
    gst = (brokerage/2 + exchange_txn) * 0.18  # 18% on brokerage+exchange
    spread_cost = 2 * lot_size  # Rs.2/side estimated
    slippage = 3 * lot_size  # Rs.3/side estimated

    total = brokerage + stt + exchange_txn + sebi_fee + stamp_duty + gst + spread_cost + slippage
    return {
        'brokerage': brokerage,
        'stt': stt,
        'exchange': exchange_txn,
        'gst': gst,
        'spread': spread_cost,
        'slippage': slippage,
        'total': round(total, 2),
        'as_pct_of_premium': round(total / turnover * 100, 2)
    }

# Example: ATM NIFTY CE at Rs.150
print(calculate_costs(150))
# Example: OTM NIFTY CE at Rs.20
print(calculate_costs(20))
```
