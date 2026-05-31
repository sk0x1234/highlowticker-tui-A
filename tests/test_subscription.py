import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
import time
import pytest
from unittest.mock import patch
from providers._subscription import SubscriptionManager, wall_clock_counts


def test_wall_clock_counts_includes_current_window():
    # Rolling windows: timestamps within last N seconds of frozen_now are counted.
    frozen_now = 65.0
    t_in = 62.0    # inside:  65 - 62 = 3s ago (<= 30, <= 60)
    t_out = 30.0   # outside: 65 - 30 = 35s ago (> 30, <= 60)

    with patch("providers._subscription.time") as mock_time:
        mock_time.time.return_value = frozen_now
        counts = wall_clock_counts([t_in, t_out])

    assert counts["30s"] == 1   # only t_in within last 30s
    assert counts["1m"] == 2    # both within last 60s


def test_wall_clock_counts_empty():
    counts = wall_clock_counts([])
    assert counts == {"30s": 0, "1m": 0, "5m": 0, "20m": 0}


@pytest.mark.asyncio
async def test_subscription_manager_batches_symbols():
    received = []

    async def subscribe_fn(symbols):
        received.append(list(symbols))

    mgr = SubscriptionManager(subscribe_fn=subscribe_fn, batch_size=2, rate_limit_per_sec=1000)
    await mgr.subscribe(["AAPL", "GOOGL", "MSFT", "AMZN", "TSLA"])
    assert len(received) == 3
    assert received[0] == ["AAPL", "GOOGL"]
    assert received[1] == ["MSFT", "AMZN"]
    assert received[2] == ["TSLA"]


@pytest.mark.asyncio
async def test_subscription_manager_single_batch():
    received = []

    async def subscribe_fn(symbols):
        received.append(list(symbols))

    mgr = SubscriptionManager(subscribe_fn=subscribe_fn, batch_size=10, rate_limit_per_sec=1000)
    await mgr.subscribe(["AAPL", "MSFT"])
    assert len(received) == 1
    assert received[0] == ["AAPL", "MSFT"]
