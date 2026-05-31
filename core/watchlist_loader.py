"""Watchlist loader — user-defined symbol lists from ~/.highlowticker/."""

import json
import os
from pathlib import Path
from typing import List, Optional

WATCHLIST_DIR = Path.home() / ".highlowticker" / "watchlists"
WATCHLIST_DEFAULT = WATCHLIST_DIR / "default.json"


class WatchlistLoadError(ValueError):
    pass


def list_watchlists() -> List[str]:
    """Return names of all available watchlists (excluding extension)."""
    if not WATCHLIST_DIR.exists():
        return []
    return [p.stem for p in WATCHLIST_DIR.iterdir() if p.suffix == ".json"]


def _load_file(path: Path) -> List[str]:
    """Load watchlist JSON file, return list of symbols."""
    if not path.exists():
        raise WatchlistLoadError(f"Watchlist not found: {path}")
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        raise WatchlistLoadError(f"Invalid watchlist file {path}: {e}")

    symbols = data if isinstance(data, list) else data.get("symbols", [])
    if not symbols or not isinstance(symbols, list):
        raise WatchlistLoadError(f"Watchlist {path} has no symbols array")

    clean = [s.strip().upper() for s in symbols if isinstance(s, str) and s.strip()]
    if not clean:
        raise WatchlistLoadError(f"Watchlist {path} is empty after cleaning")
    return clean


def load_watchlist(name: str) -> List[str]:
    """Load a named watchlist from ~/.highlowticker/watchlists/{name}.json."""
    path = WATCHLIST_DIR / f"{name}.json"
    return _load_file(path)


def load_default_watchlist() -> List[str]:
    """Load the default watchlist (~/.highlowticker/watchlists/default.json)."""
    return _load_file(WATCHLIST_DEFAULT)


def save_watchlist(name: str, symbols: List[str], description: str = "") -> None:
    """Save a watchlist to disk."""
    WATCHLIST_DIR.mkdir(parents=True, exist_ok=True)
    path = WATCHLIST_DIR / f"{name}.json"
    data = {"name": name, "symbols": sorted(set(s.strip().upper() for s in symbols))}
    if description:
        data["description"] = description
    path.write_text(json.dumps(data, indent=2) + "\n")
