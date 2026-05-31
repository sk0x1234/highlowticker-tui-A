# HighLow TUI

Session highs and lows in your terminal.

Tracks every stock making a new intraday high or low — color-coded by frequency, volume spikes, and % change. Built for active traders, who want a personal 'speedometer' of the market at any given moment.

## Quickstart

```bash
git clone https://github.com/jach8/highlowticker-tui
cd highlowticker-tui
python3 -m venv highlowticker-venv
source highlowticker-venv/bin/activate  # Windows: highlowticker-venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

That's it. No config required — runs on Yahoo Finance (90s polling) out of the box.

> To exit the venv, run `deactivate`. To delete it, run `rm -rf highlowticker-venv`.

---

## Massive.com (real-time equities)

To stream live equity data from Massive.com:

**1. Configure `~/.highlowticker/config.toml`:**

```toml
[equity]
broker = "massive"
```

**2. Install with Massive support:**

```bash
pip install -r requirements.txt -r requirements-massive.txt
```

**3. Add your API key to `.env`:**

```bash
MASSIVE_API_KEY=your_api_key_here
```

---

## Providers

Current providers are registered in `providers/registry.py`:

| Broker | Asset class | Notes |
|--------|-------------|-------|
| `yahoo` | Equity | 90-second polling via Yahoo Finance |
| `massive` | Equity | Real-time Massive.com WebSocket |

Future feeds such as Schwab, Alpaca, IBKR, NinjaTrader, and futures adapters can
be added as normal providers in the registry.

---

## Controls

| Key | Action |
|-----|--------|
| `s` | Settings — view and edit highlight thresholds |
| `Tab` | Switch between equity / crypto (if both configured) |
| `q` | Quit |

---

## Highlight colors

| Color | Meaning |
|-------|---------|
| Flash | Most recent new high/low |
| Yellow | First occurrence this session |
| Orange | Same symbol hitting new extremes repeatedly |
| Purple | Significant % move vs prior entry |
| Pink | Volume spike |
| Green bg | 52-week high |
| Red bg | 52-week low |

Thresholds are in `config/highlight.json` and hot-reloadable via `s`.
