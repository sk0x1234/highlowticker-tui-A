"""ReplayProvider — streams historical 1m data as if it were live."""

import asyncio
from datetime import datetime, timezone
from typing import AsyncIterator, Dict, List, Optional

import yfinance as yf

BATCH_MINUTES = 5  # group bars into 5-minute chunks


class ReplayProvider:
    """Downloads 1m bars for a historical date and streams them as HIGHLOW_UPDATEs.

    Each "tick" replays a BATCH_MINUTES window of data.  Session highs/lows
    are tracked across the full day so the emitted message matches the live
    YahooFinanceProvider contract.
    """

    def __init__(self, symbols: List[str], date_str: str) -> None:
        self.symbols = list(symbols)
        self.date_str = date_str
        self._session_highs: Dict[str, float] = {}
        self._session_lows: Dict[str, float] = {}
        self._high_counts: Dict[str, int] = {}
        self._low_counts: Dict[str, int] = {}
        self._last_prices: Dict[str, float] = {}
        self._open_prices: Dict[str, float] = {}

    async def connect(self) -> None:
        pass

    async def stream(self) -> AsyncIterator[dict]:
        dt = datetime.strptime(self.date_str, "%d-%m-%Y")
        start = dt.strftime("%Y-%m-%d")
        end = dt.strftime("%Y-%m-%d")

        raw = yf.download(
            tickers=self.symbols,
            start=start,
            end=end,
            interval="1m",
            group_by="ticker",
            auto_adjust=True,
            progress=False,
            threads=True,
        )

        if raw is None or raw.empty:
            raise RuntimeError(f"[ReplayProvider] No 1m data for {self.date_str}")

        # Determine which symbols actually have data
        active = [s for s in self.symbols if s in raw.columns.get_level_values(1).unique()]

        # Collect all minutes across all symbols into time-ordered buckets
        all_minutes: Dict[datetime, Dict[str, dict]] = {}
        for sym in active:
            try:
                df = raw[sym].dropna(how="all")
                for ts, row in df.iterrows():
                    ts_key = ts.to_pydatetime().replace(second=0, microsecond=0, tzinfo=None)
                    all_minutes.setdefault(ts_key, {})[sym] = {
                        "high": float(row.get("High", 0) or 0),
                        "low": float(row.get("Low", 0) or 0),
                        "close": float(row.get("Close", 0) or 0),
                        "open": float(row.get("Open", 0) or 0),
                    }
            except (KeyError, Exception):
                pass

        if not all_minutes:
            raise RuntimeError(f"[ReplayProvider] No parsed minute bars for {self.date_str}")

        sorted_ts = sorted(all_minutes.keys())

        # Filter to market hours (9:30–16:00 ET / approximated UTC-4)
        filtered_ts = [t for t in sorted_ts if (t.hour > 9 or (t.hour == 9 and t.minute >= 30)) and t.hour < 16]
        if not filtered_ts:
            raise RuntimeError(f"[ReplayProvider] No market-hours data for {self.date_str}")

        # Group into BATCH_MINUTES chunks
        for i in range(0, len(filtered_ts), BATCH_MINUTES):
            chunk_ts = filtered_ts[i : i + BATCH_MINUTES]

            # Compute cumulative stats across this chunk
            new_highs: Dict[str, int] = {}
            new_lows: Dict[str, int] = {}
            last_high: Dict[str, float] = {}
            last_low: Dict[str, float] = {}
            current_prices: Dict[str, float] = {}
            percent_change: Dict[str, float] = {}

            for ts in chunk_ts:
                for sym, bar in all_minutes[ts].items():
                    high = bar["high"]
                    low = bar["low"]
                    close = bar["close"]
                    open_ = bar["open"]

                    last_high[sym] = high
                    last_low[sym] = low
                    current_prices[sym] = close
                    pct = round((close - open_) / open_ * 100, 2) if open_ else 0.0
                    percent_change[sym] = pct

                    if sym not in self._session_highs:
                        self._session_highs[sym] = high
                        self._session_lows[sym] = low
                        self._high_counts[sym] = 0
                        self._low_counts[sym] = 0
                        self._open_prices[sym] = open_
                    else:
                        if high > self._session_highs[sym]:
                            self._high_counts[sym] += 1
                            self._session_highs[sym] = high
                            new_highs[sym] = self._high_counts[sym]
                        if low < self._session_lows[sym]:
                            self._low_counts[sym] += 1
                            self._session_lows[sym] = low
                            new_lows[sym] = self._low_counts[sym]

            # Only emit if something changed this chunk
            if not new_highs and not new_lows:
                continue

            yield {
                "type": "HIGHLOW_UPDATE",
                "data": {
                    "newHighs": new_highs,
                    "newLows": new_lows,
                    "lastHigh": last_high,
                    "lastLow": last_low,
                    "week52Highs": [],
                    "week52Lows": [],
                    "percentChange": percent_change,
                    "highCounts": {},
                    "lowCounts": {},
                    "indexPrices": {
                        "SPY": current_prices.get("SPY", 0.0),
                        "DIA": current_prices.get("DIA", 0.0),
                        "QQQ": current_prices.get("QQQ", 0.0),
                    },
                    "volumeSpikes": {},
                },
            }

            await asyncio.sleep(0)  # yield control so UI can refresh

    async def disconnect(self) -> None:
        pass

    def get_metadata(self) -> dict:
        return {
            "name": f"Replay {self.date_str}",
            "refresh_rate": 0,
            "is_realtime": False,
        }
