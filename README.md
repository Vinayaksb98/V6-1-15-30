# Nifty 500 5-Point Turnaround BO (Anti-Trap) Scanner

## Run locally
```bash
pip install -r requirements.txt
streamlit run app.py
```

## How to use
1. Open the app.
2. Select **1 Minute**, **15 Minutes**, or **30 Minutes** from the sidebar.
3. Click **Scan Nifty 500**.
4. Review qualifying signals and download the current results or recorded history.

## Strategy
The supplied strategy is retained:
- MACD (12, 26, 9) above zero.
- Current MACD greater than the previous lookback-window MACD peak.
- Latest completed candle close above the previous lookback-window high.
- Volume greater than the prior lookback-window average multiplied by the interval multiplier.
- Recent swing low greater than or equal to the older swing low.
- Initial stop-loss risk positive and within the interval's maximum risk.
- Target = entry + 2.5 × (entry − stop loss).

## Interval parameters
| Setting | 1 Minute | 15 Minutes | 30 Minutes |
|---|---:|---:|---:|
| Yahoo interval | 1m | 15m | 30m |
| Yahoo period | 5d | 60d | 60d |
| Lookback | 60 | 20 | 20 |
| Swing-low lookback | 30 | 12 | 12 |
| Volume multiplier | 2.0x | 1.5x | 1.5x |
| Maximum initial SL risk | 1.5% | 4.0% | 4.0% |

## Universe
The app loads the official NSE Nifty 500 constituent CSV. It refuses to silently scan a smaller or substitute universe if the official CSV cannot be loaded.

## Signal history
`turnaround_signals_history.csv` is created in the app working directory. A signal is stored once per ticker, interval and candle timestamp. Recorded entry, SL and target are not overwritten by later scans. Keep/download this CSV for your own backtesting and backups.

## Important data notes
- Yahoo Finance intraday history/availability can vary and is not an exchange-grade real-time feed.
- The app evaluates completed candles only; the current still-forming candle is excluded.
- A scan is a snapshot when you press the button; it is not an always-running background service.
- A stock can independently qualify on any selected interval. No three-timeframe agreement is required.
- This scanner is a research tool, not an automated order execution system.
