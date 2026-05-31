"""MassiveProvider — real-time equities via Massive.com WebSocket."""
import asyncio
import time
from typing import AsyncIterator, Dict, List, Optional, TYPE_CHECKING

from providers._subscription import wall_clock_counts
from providers._volume import VolumeTracker

if TYPE_CHECKING:
    from massive import WebSocketClient

PRUNE_WINDOW = 1200  # seconds (20 min)


class MassiveProvider:
    """Streams Massive.com equity trades/aggregates and tracks highs/lows.

    Providers still emit the legacy HIGHLOW_UPDATE contract until the core
    market-observation refactor lands.
    """

    def __init__(self, api_key: str, symbols: List[str], market: str = "stocks") -> None:
        self.api_key = api_key
        self.symbols = list(symbols)
        self.market = market
        self._queue: asyncio.Queue = asyncio.Queue()
        self._client: Optional["WebSocketClient"] = None
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event = asyncio.Event()

        self._session_highs: Dict[str, float] = {}
        self._session_lows: Dict[str, float] = {}
        self._baselines: Dict[str, float] = {}
        self._high_counts: Dict[str, int] = {}
        self._low_counts: Dict[str, int] = {}
        self._high_timestamps: List[float] = []
        self._low_timestamps: List[float] = []
        self._current_prices: Dict[str, float] = {}
        self._open_prices: Dict[str, float] = {}
        self._vol_tracker = VolumeTracker()
        self._volume_spikes: Dict[str, float] = {}

    def _on_message(self, messages) -> None:
        """Massive callback; may receive one message or a list of messages."""
        if self._loop is None or self._loop.is_closed():
            return
        if not isinstance(messages, list):
            messages = [messages]
        for message in messages:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, message)

    async def connect(self) -> None:
        try:
            from massive import WebSocketClient
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Massive provider requires the massive package. "
                "Install dependencies with: pip install -r requirements.txt -r requirements-massive.txt"
            ) from exc

        self._stop_event.clear()
        self._loop = asyncio.get_event_loop()
        subscriptions = [f"T.{symbol}" for symbol in self.symbols]
        self._client = WebSocketClient(
            api_key=self.api_key,
            market=self.market,
            subscriptions=subscriptions,
        )
        self._task = asyncio.create_task(asyncio.to_thread(self._client.run, self._on_message))

    async def stream(self) -> AsyncIterator[dict]:
        while not self._stop_event.is_set():
            try:
                message = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            # Emit TRADE_UPDATE for every incoming tick with a price
            sym = self._field(message, "sym", "symbol")
            price = self._field(message, "p", "price")
            size = self._field(message, "s", "size")
            if sym and price is not None:
                try:
                    pf = float(price)
                    si = int(size) if size is not None else 0
                    if pf > 0:
                        yield {
                            "type": "TRADE_UPDATE",
                            "data": {
                                "symbol": str(sym),
                                "price": pf,
                                "size": si,
                                "timestamp": time.time(),
                            },
                        }
                except (TypeError, ValueError):
                    pass

            update = self._handle_message(message)
            if update:
                yield update

    def _handle_message(self, message) -> Optional[dict]:
        symbol = self._field(message, "sym", "symbol")
        price = self._field(message, "p", "price")
        high = self._field(message, "h", "high")
        low = self._field(message, "l", "low")
        close = self._field(message, "c", "close")
        open_price = self._field(message, "o", "open")
        volume = self._field(message, "v", "volume")

        if price is None:
            price = close
        if not symbol or price is None:
            return None

        try:
            price = float(price)
        except (TypeError, ValueError):
            return None
        if price <= 0:
            return None

        ts = time.time()
        symbol = str(symbol)
        self._current_prices[symbol] = price

        if open_price not in (None, 0):
            self._open_prices.setdefault(symbol, float(open_price))

        if volume not in (None, 0):
            ratio = self._vol_tracker.record(symbol, float(volume), ts)
            if ratio is not None:
                if ratio > 1.0:
                    self._volume_spikes[symbol] = ratio
                else:
                    self._volume_spikes.pop(symbol, None)

        current_high = float(high) if high not in (None, 0) else price
        current_low = float(low) if low not in (None, 0) else price

        if symbol not in self._baselines:
            self._baselines[symbol] = price
            self._session_highs[symbol] = current_high
            self._session_lows[symbol] = current_low
            self._high_counts[symbol] = 0
            self._low_counts[symbol] = 0
            return None

        updated = False
        if current_high > self._session_highs[symbol]:
            self._session_highs[symbol] = current_high
            self._high_counts[symbol] += 1
            self._high_timestamps.append(ts)
            updated = True
        if current_low < self._session_lows[symbol]:
            self._session_lows[symbol] = current_low
            self._low_counts[symbol] += 1
            self._low_timestamps.append(ts)
            updated = True

        if not updated:
            return None

        cutoff = ts - PRUNE_WINDOW
        self._high_timestamps = [t for t in self._high_timestamps if t > cutoff]
        self._low_timestamps = [t for t in self._low_timestamps if t > cutoff]

        return {
            "type": "HIGHLOW_UPDATE",
            "data": {
                "newHighs": {s: c for s, c in self._high_counts.items() if c > 0},
                "newLows": {s: c for s, c in self._low_counts.items() if c > 0},
                "lastHigh": dict(self._session_highs),
                "lastLow": dict(self._session_lows),
                "week52Highs": [],
                "week52Lows": [],
                "percentChange": self._percent_changes(),
                "highCounts": wall_clock_counts(self._high_timestamps),
                "lowCounts": wall_clock_counts(self._low_timestamps),
                "indexPrices": {
                    "SPY": self._current_prices.get("SPY", 0.0),
                    "DIA": self._current_prices.get("DIA", 0.0),
                    "QQQ": self._current_prices.get("QQQ", 0.0),
                },
                "volumeSpikes": dict(self._volume_spikes),
            },
        }

    def _percent_changes(self) -> Dict[str, float]:
        result = {}
        for symbol, price in self._current_prices.items():
            ref = self._open_prices.get(symbol) or self._baselines.get(symbol)
            if ref:
                result[symbol] = round((price - ref) / ref * 100, 2)
        return result

    @staticmethod
    def _field(message, *names):
        for name in names:
            if isinstance(message, dict) and name in message:
                return message[name]
            value = getattr(message, name, None)
            if value is not None:
                return value
        return None

    async def disconnect(self) -> None:
        self._stop_event.set()
        if self._client:
            close = getattr(self._client, "close", None)
            if close:
                result = close()
                if asyncio.iscoroutine(result):
                    await result
            self._client = None
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, RuntimeError):
                pass
            self._task = None

    def get_metadata(self) -> dict:
        return {"name": f"Massive {self.market}", "refresh_rate": 0.0, "is_realtime": True}
