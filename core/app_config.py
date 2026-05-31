"""Load and validate ~/.highlowticker/config.toml."""
from pathlib import Path
from typing import Optional

from providers.registry import provider_names

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore[no-redef]

CONFIG_PATH = Path.home() / ".highlowticker" / "config.toml"

EQUITY_BROKERS = provider_names("equity")


class ConfigError(ValueError):
    pass


def load_config() -> dict:
    """Return parsed config dict. Empty dict if no config file exists."""
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH, "rb") as f:
        return tomllib.load(f)


def get_equity_broker(cfg: dict) -> Optional[str]:
    """Return equity broker name or None if not configured."""
    broker = cfg.get("equity", {}).get("broker")
    if broker is None:
        return None
    if broker not in EQUITY_BROKERS:
        raise ConfigError(
            f"Unknown equity broker '{broker}'. Valid options: {sorted(EQUITY_BROKERS)}"
        )
    return broker
