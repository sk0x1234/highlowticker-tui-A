"""OptionsFlowProvider — real-time SPY options flow via Massive."""

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Dict, List, Optional

OPRA_RE = re.compile(
    r"^([A-Z]+)"      # underlying symbol
    r"(\d{2}\d{2}\d{2})"  # YYMMDD
    r"([CP])"         # Call/Put
    r"(\d{8})"        # strike * 1000
)


def parse_opra(ticker: str) -> Optional[dict]:
    """Parse an OPRA option ticker into components."""
    m = OPRA_RE.match(ticker)
    if not m:
        return None
    underlying = m.group(1)
    yymmdd = m.group(2)
    ctype = "call" if m.group(3) == "C" else "put"
    strike = int(m.group(4)) / 1000.0
    expiry = f"20{yymmdd[0:2]}-{yymmdd[2:4]}-{yymmdd[4:6]}"
    return {"underlying": underlying, "type": ctype, "strike": strike, "expiry": expiry}


@dataclass
class FlowEvent:
    ticker: str
    contract_type: str
    strike: float
    expiry: str
    price: float
    size: int
    premium: float
    timestamp: float


class OptionsFlowProvider:
    """Fetches the SPY option chain via REST, subscribes to trades via WebSocket,
    and streams flow events + summary statistics."""

    def __init__(self, api_key: str, symbol: str = "SPY") -> None:
        self.api_key = api_key
        self.symbol = symbol.upper()
        self._contracts: Dict[str, dict] = {}  # ticker -> {type, strike, expiry}
        self._flow_tape: List[FlowEvent] = []
        self._call_premium: float = 0.0
        self._put_premium: float = 0.0
        self._call_trades: int = 0
        self._put_trades: int = 0
        self._call_contracts: int = 0
        self._put_contracts: int = 0
        self._notable: List[FlowEvent] = []  # top premium trades

        self._queue: asyncio.Queue = asyncio.Queue()
        self._client: Optional[object] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event = asyncio.Event()
        self._task: Optional[asyncio.Task] = None

    async def connect(self) -> None:
        try:
            from massive import WebSocketClient
            from massive.rest import SnapshotClient
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Options provider requires the massive package. "
                "Install: pip install -r requirements.txt -r requirements-massive.txt"
            ) from exc

        self._stop_event.clear()
        self._loop = asyncio.get_event_loop()

        # 1. Fetch the option chain via REST to get active contracts
        rest = SnapshotClient(
            api_key=self.api_key,
            connect_timeout=10, read_timeout=30,
            num_pools=1, retries=2,
            base="https://api.massive.com",
            pagination=False, verbose=False, trace=False,
        )
        chain = list(rest.list_snapshot_options_chain(self.symbol))

        # Build contract lookup: ticker -> {type, strike, expiry}
        active = []
        for c in chain:
            if not c.details or not c.details.ticker:
                continue
            ticker = c.details.ticker
            ct = c.details.contract_type  # "call" / "put"
            strike = c.details.strike_price
            expiry = c.details.expiration_date  # "YYYY-MM-DD"
            self._contracts[ticker] = {
                "type": ct,
                "strike": strike,
                "expiry": expiry,
            }
            active.append(ticker)

        if not active:
            raise RuntimeError(f"[OptionsFlow] No option contracts found for {self.symbol}")

        # 2. Subscribe to trades for all active contracts
        subscriptions = [f"T.{t}" for t in active]
        self._client = WebSocketClient(
            api_key=self.api_key,
            market="options",
            subscriptions=subscriptions,
        )
        self._task = asyncio.create_task(
            asyncio.to_thread(self._client.run, self._on_message)
        )

    def _on_message(self, messages) -> None:
        """Massive callback for incoming messages."""
        if self._loop is None or self._loop.is_closed():
            return
        if not isinstance(messages, list):
            messages = [messages]
        for msg in messages:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, msg)

    async def stream(self) -> AsyncIterator[dict]:
        BATCH_INTERVAL = 2.0  # seconds between summary emit
        last_emit = 0.0

        while not self._stop_event.is_set():
            try:
                msg = await asyncio.wait_for(self._queue.get(), timeout=0.2)
            except asyncio.TimeoutError:
                # Time-based emit for summary updates
                if time.time() - last_emit >= BATCH_INTERVAL:
                    last_emit = time.time()
                    summary = self._build_summary()
                    if summary:
                        yield {"type": "OPTIONS_FLOW_SUMMARY", "data": summary}
                continue

            event = self._process_trade(msg)
            if event is None:
                continue

            self._flow_tape.append(event)
            if len(self._flow_tape) > 500:
                self._flow_tape = self._flow_tape[-250:]

            # Update aggregate stats
            premium = event.premium
            if event.contract_type == "call":
                self._call_premium += premium
                self._call_trades += 1
                self._call_contracts += event.size
            else:
                self._put_premium += premium
                self._put_trades += 1
                self._put_contracts += event.size

            # Track notable trades (top premium)
            if premium >= 100_000:  # $100K+
                self._notable.append(event)
                self._notable.sort(key=lambda e: e.premium, reverse=True)
                self._notable = self._notable[:20]

            # Emit trade event immediately
            yield {
                "type": "OPTIONS_FLOW_TRADE",
                "data": {
                    "event": {
                        "ticker": event.ticker,
                        "contract_type": event.contract_type,
                        "strike": event.strike,
                        "expiry": event.expiry,
                        "price": event.price,
                        "size": event.size,
                        "premium": premium,
                    },
                    "summary": self._build_summary(),
                },
            }

    @staticmethod
    def _get_field(msg, *names):
        """Extract a field from a dataclass or dict by trying multiple names."""
        if isinstance(msg, dict):
            for name in names:
                val = msg.get(name)
                if val is not None:
                    return val
        else:
            for name in names:
                val = getattr(msg, name, None)
                if val is not None:
                    return val
        return None

    def _process_trade(self, msg) -> Optional[FlowEvent]:
        """Process a trade message into a FlowEvent."""
        symbol = self._get_field(msg, "sym", "symbol")
        price = self._get_field(msg, "p", "price")
        size = self._get_field(msg, "s", "size")
        if not symbol or price is None or not size:
            return None

        try:
            price = float(price)
            size = int(size)
        except (TypeError, ValueError):
            return None

        if price <= 0 or size <= 0:
            return None

        symbol = str(symbol)
        contract = self._contracts.get(symbol)
        if not contract:
            # Try parsing OPRA directly
            parsed = parse_opra(symbol)
            if parsed:
                contract = {
                    "type": parsed["type"],
                    "strike": parsed["strike"],
                    "expiry": parsed["expiry"],
                }
                self._contracts[symbol] = contract
            else:
                return None

        premium = round(price * size * 100, 2)

        return FlowEvent(
            ticker=symbol,
            contract_type=contract["type"],
            strike=contract["strike"],
            expiry=contract["expiry"],
            price=price,
            size=size,
            premium=premium,
            timestamp=time.time(),
        )

    def _build_summary(self) -> dict:
        total_premium = self._call_premium + self._put_premium
        pc_ratio = round(self._put_premium / self._call_premium, 2) if self._call_premium > 0 else 0.0
        notable = [
            {
                "ticker": e.ticker,
                "contract_type": e.contract_type,
                "strike": e.strike,
                "expiry": e.expiry,
                "premium": e.premium,
                "size": e.size,
            }
            for e in self._notable[:10]
        ]
        return {
            "call_premium": round(self._call_premium, 0),
            "put_premium": round(self._put_premium, 0),
            "total_premium": round(total_premium, 0),
            "put_call_ratio": pc_ratio,
            "call_trades": self._call_trades,
            "put_trades": self._put_trades,
            "call_contracts": self._call_contracts,
            "put_contracts": self._put_contracts,
            "total_contracts": self._call_contracts + self._put_contracts,
            "contracts_count": len(self._contracts),
            "notable_trades": notable,
            "symbol": self.symbol,
        }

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
        return {"name": f"Options Flow {self.symbol}", "refresh_rate": 0.0, "is_realtime": True}
