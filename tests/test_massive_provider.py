import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from providers.base import DataProvider
from providers.massive_provider import MassiveProvider


def test_massive_satisfies_protocol():
    provider = MassiveProvider("key", ["SPY"])
    assert isinstance(provider, DataProvider)


def test_metadata():
    provider = MassiveProvider("key", ["SPY"])
    meta = provider.get_metadata()
    assert meta["name"] == "Massive"
    assert meta["is_realtime"] is True


def test_handle_message_baseline_no_update():
    provider = MassiveProvider("key", ["SPY"])
    result = provider._handle_message({"sym": "SPY", "p": 500.0})
    assert result is None


def test_handle_message_new_high_emits_update():
    provider = MassiveProvider("key", ["SPY"])
    provider._handle_message({"sym": "SPY", "p": 500.0})
    result = provider._handle_message({"sym": "SPY", "p": 501.0})
    assert result is not None
    assert result["type"] == "HIGHLOW_UPDATE"
    assert result["data"]["newHighs"]["SPY"] == 1


def test_handle_message_new_low_emits_update():
    provider = MassiveProvider("key", ["SPY"])
    provider._handle_message({"sym": "SPY", "p": 500.0})
    result = provider._handle_message({"sym": "SPY", "p": 499.0})
    assert result is not None
    assert result["data"]["newLows"]["SPY"] == 1
