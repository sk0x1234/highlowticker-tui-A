"""Instantiate the correct DataProvider from config + env vars."""
import os
from typing import Dict, List

from providers.registry import get_provider_spec, missing_required_package

DOCS_URL = "README.md"


class ProviderLoadError(RuntimeError):
    pass


def _require_env(*names: str, broker: str, docs_url: str) -> Dict[str, str]:
    """Return env var values or raise ProviderLoadError if any are missing."""
    result = {}
    for name in names:
        val = os.getenv(name, "").strip()
        if not val:
            raise ProviderLoadError(
                f"[HighlowTicker] {broker} requires env var {name}.\n"
                f"  Setup guide: {docs_url}"
            )
        result[name] = val
    return result


def load_equity_provider(broker: str, symbols: List[str]):
    """Return a DataProvider instance for the given equity broker."""
    return _load_provider("equity", broker, symbols)


def _load_provider(asset_class: str, broker: str, symbols: List[str]):
    spec = get_provider_spec(asset_class, broker)
    if spec is None:
        raise ProviderLoadError(f"Unknown {asset_class} broker: {broker}")

    creds = _require_env(*spec.env_vars, broker=broker, docs_url=DOCS_URL)
    if missing_required_package(spec):
        hint = f"\n  Install: pip install -r requirements.txt -r requirements-{broker}.txt"
        raise ProviderLoadError(
            f"{broker} provider requires package '{spec.required_package}'.{hint}"
        )
    return spec.factory(symbols, creds)
