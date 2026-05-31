import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from unittest.mock import patch
import pytest
from providers._subscription import wall_clock_counts


def test_30s_bar_snaps_to_boundary():
    """A timestamp from outside the rolling 30s window must NOT be counted."""
    with patch("providers._subscription.time") as mock_time:
        mock_time.time.return_value = 65.0
        counts = wall_clock_counts([30.0])
    # frozen_now=65, 65-30=35 > 30, so not counted
    assert counts["30s"] == 0


def test_30s_bar_counts_current_window():
    """A timestamp inside the rolling 30s window MUST be counted."""
    with patch("providers._subscription.time") as mock_time:
        mock_time.time.return_value = 95.0
        counts = wall_clock_counts([85.0])
    # frozen_now=95, 95-85=10 <= 30
    assert counts["30s"] == 1


def test_1m_bar_counts_since_minute_boundary():
    """A timestamp within the last 60s is in the 1m window."""
    with patch("providers._subscription.time") as mock_time:
        mock_time.time.return_value = 95.0
        counts = wall_clock_counts([85.0])
    # frozen_now=95, 95-85=10 <= 60
    assert counts["1m"] == 1


def test_multiple_timestamps_counted_correctly():
    with patch("providers._subscription.time") as mock_time:
        mock_time.time.return_value = 100.0
        timestamps = [
            99.0,   # in 30s window
            98.0,   # in 30s window
            50.0,   # NOT in 30s window (100-50=50 > 30)
        ]
        counts = wall_clock_counts(timestamps)
    # frozen_now=100: 100-99=1, 100-98=2, 100-50=50
    # frozen_now=100: 100-99=1, 100-98=2 (≤30, so count=2)
    #                 100-50=50 (>30, so NOT in 30s, but ≤60 so in 1m)
    assert counts["30s"] == 2
    assert counts["1m"] == 3
    assert counts["5m"] == 3
    assert counts["20m"] == 3
