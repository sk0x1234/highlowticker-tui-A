import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from core.provider_loader import _require_env, load_equity_provider, ProviderLoadError
from providers.registry import get_provider_spec, provider_names
from providers.yahoo_provider import YahooFinanceProvider


def test_require_env_returns_values(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "mykey")
    monkeypatch.setenv("ALPACA_API_SECRET", "mysecret")
    result = _require_env("ALPACA_API_KEY", "ALPACA_API_SECRET", broker="alpaca", docs_url="https://example.com")
    assert result["ALPACA_API_KEY"] == "mykey"
    assert result["ALPACA_API_SECRET"] == "mysecret"


def test_require_env_raises_on_missing(monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    with pytest.raises(ProviderLoadError, match="ALPACA_API_KEY"):
        _require_env("ALPACA_API_KEY", broker="alpaca", docs_url="https://example.com")


def test_load_equity_provider_returns_yahoo():
    provider = load_equity_provider("yahoo", ["SPY"])
    assert isinstance(provider, YahooFinanceProvider)


def test_load_equity_provider_rejects_unknown():
    with pytest.raises(ProviderLoadError, match="Unknown equity broker"):
        load_equity_provider("alpaca", ["SPY"])


def test_registry_lists_current_providers():
    assert provider_names("equity") == {"yahoo", "massive"}
    assert get_provider_spec("equity", "yahoo") is not None
    assert get_provider_spec("equity", "massive") is not None
