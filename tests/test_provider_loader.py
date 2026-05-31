import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from core.provider_loader import _require_env, load_equity_provider, ProviderLoadError
from providers.registry import get_provider_spec, provider_names
from providers.massive_provider import MassiveProvider


def test_require_env_returns_values(monkeypatch):
    monkeypatch.setenv("MASSIVE_API_KEY", "mykey")
    result = _require_env("MASSIVE_API_KEY", broker="massive", docs_url="https://example.com")
    assert result["MASSIVE_API_KEY"] == "mykey"


def test_require_env_raises_on_missing(monkeypatch):
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    with pytest.raises(ProviderLoadError, match="MASSIVE_API_KEY"):
        _require_env("MASSIVE_API_KEY", broker="massive", docs_url="https://example.com")


def test_load_equity_provider_rejects_unknown():
    with pytest.raises(ProviderLoadError, match="Unknown equity broker"):
        load_equity_provider("alpaca", ["SPY"])


def test_registry_lists_current_providers():
    assert provider_names("equity") == {"massive"}
    assert get_provider_spec("equity", "massive") is not None
