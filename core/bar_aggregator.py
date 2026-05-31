"""BarAggregator — accumulate trade ticks into OHLCV bars at multiple timeframes."""

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

# Ordered list for display: (label, seconds)
TIMEFRAMES = [
    ("1m", 60),
    ("2m", 120),
    ("3m", 180),
    ("5m", 300),
    ("15m", 900),
    ("30m", 1800),
    ("1h", 3600),
    ("4h", 14400),
]

TIMEFRAME_SECS = [tf[1] for tf in TIMEFRAMES]


@dataclass
class Bar:
    """Single OHLCV bar."""
    timestamp: float   # bar open time (epoch seconds, aligned to timeframe)
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def is_up(self) -> bool:
        return self.close >= self.open

    @property
    def direction(self) -> str:
        return "up" if self.is_up else "down"


class BarAggregator:
    """Accumulates trade ticks into OHLCV bars for multiple timeframes.

    Thread-safe for the provider callback pattern: call ``on_trade`` from
    any thread; read ``get_bars`` from the asyncio app thread.
    """

    def __init__(self, max_bars: int = 100) -> None:
        self._max_bars = max_bars
        # _bars[symbol][timeframe_sec] = [Bar, ...]
        self._bars: Dict[str, Dict[int, List[Bar]]] = {}
        # _current_bar[symbol][timeframe_sec] = Bar (in-progress, not yet in _bars)
        self._current: Dict[str, Dict[int, Bar]] = {}

    def on_trade(self, symbol: str, price: float, size: int, timestamp: Optional[float] = None) -> None:
        """Feed a single trade tick into the aggregator."""
        if price <= 0 or size <= 0:
            return
        ts = timestamp if timestamp is not None else time.time()

        for tf_sec in TIMEFRAME_SECS:
            bar_time = int(ts // tf_sec) * tf_sec
            curr = self._current.setdefault(symbol, {}).get(tf_sec)

            if curr and curr.timestamp == bar_time:
                # Update in-progress bar
                if price > curr.high:
                    curr.high = price
                if price < curr.low:
                    curr.low = price
                curr.close = price
                curr.volume += size
            else:
                # Finalise previous bar, start new one
                if curr:
                    self._finalise(symbol, tf_sec, curr)
                self._current[symbol][tf_sec] = Bar(
                    timestamp=bar_time,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=size,
                )

    def _finalise(self, symbol: str, tf_sec: int, bar: Bar) -> None:
        """Move a completed bar into the permanent store."""
        sym_bars = self._bars.setdefault(symbol, {})
        tf_bars = sym_bars.setdefault(tf_sec, [])
        tf_bars.append(bar)
        if len(tf_bars) > self._max_bars:
            tf_bars.pop(0)

    def get_bars(self, symbol: str, tf_sec: int, limit: int = 60) -> List[Bar]:
        """Return the last ``limit`` completed bars for a symbol + timeframe."""
        bars = self._bars.get(symbol, {}).get(tf_sec, [])
        return bars[-limit:]

    def get_current_bar(self, symbol: str, tf_sec: int) -> Optional[Bar]:
        """Return the in-progress bar (if any) for real-time display."""
        return self._current.get(symbol, {}).get(tf_sec)

    def all_symbols(self) -> List[str]:
        return list(self._bars.keys())

    def clear(self) -> None:
        self._bars.clear()
        self._current.clear()
