"""Provider registry for market data adapters."""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import Callable, Dict, List, Literal, Mapping

AssetClass = Literal["equity", "crypto"]


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    asset_class: AssetClass
    factory: Callable[[List[str], Mapping[str, str]], object]
    env_vars: tuple[str, ...] = ()
    required_package: str | None = None
    install_hint: str | None = None


def _yahoo_factory(symbols: List[str], credentials: Mapping[str, str]) -> object:
    from providers.yahoo_provider import YahooFinanceProvider

    return YahooFinanceProvider(symbols)


def _massive_factory(symbols: List[str], credentials: Mapping[str, str]) -> object:
    from providers.massive_provider import MassiveProvider

    return MassiveProvider(credentials["MASSIVE_API_KEY"], symbols)


PROVIDERS: Dict[str, ProviderSpec] = {
    "yahoo": ProviderSpec(
        name="yahoo",
        asset_class="equity",
        factory=_yahoo_factory,
    ),
    "massive": ProviderSpec(
        name="massive",
        asset_class="equity",
        factory=_massive_factory,
        env_vars=("MASSIVE_API_KEY",),
        required_package="massive",
        install_hint="pip install -r requirements.txt",
    ),
}


def providers_for(asset_class: AssetClass) -> Dict[str, ProviderSpec]:
    return {
        name: spec
        for name, spec in PROVIDERS.items()
        if spec.asset_class == asset_class
    }


def provider_names(asset_class: AssetClass) -> set[str]:
    return set(providers_for(asset_class))


def get_provider_spec(asset_class: AssetClass, name: str) -> ProviderSpec | None:
    spec = PROVIDERS.get(name)
    if spec is None or spec.asset_class != asset_class:
        return None
    return spec


def missing_required_package(spec: ProviderSpec) -> bool:
    return bool(
        spec.required_package
        and importlib.util.find_spec(spec.required_package) is None
    )
