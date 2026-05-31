#!/usr/bin/env python3
"""
HighLow TUI: terminal UI for session highs/lows.
Run from highlow-tui directory: python app.py
"""
import asyncio
import json
import sys
import time
from pathlib import Path

import os, certifi                             
os.environ.setdefault("SSL_CERT_FILE", certifi.where())                                  
os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where()) 

# Ensure project root and core are on path
_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / 'core'))

from dataclasses import dataclass, field

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Static, Header, Footer, Button, Label
from textual.screen import Screen
from rich.text import Text
from rich.style import Style

from core.bar_aggregator import BarAggregator, TIMEFRAMES, TIMEFRAME_SECS
from core.watchlist_loader import load_watchlist, WatchlistLoadError, list_watchlists

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore[no-redef]

MAX_TABLE_ROWS = 50
RATE_BAR_WIDTH = 18
RATE_TIMEFRAMES = ["20m", "5m", "1m", "30s"]


def make_bar(value: float, max_val: float, width: int = RATE_BAR_WIDTH, reverse: bool = False) -> str:
    filled = min(int(value / max_val * width), width) if max_val > 0 else 0
    bar = "█" * filled + "░" * (width - filled)
    return bar[::-1] if reverse else bar


def _fmt_vol(v: float) -> str:
    """Format volume: 1.2M / 450K / 1,200."""
    if v >= 1_000_000_000:
        return f"{v/1_000_000_000:.1f}B"
    if v >= 1_000_000:
        return f"{v/1_000_000:.1f}M"
    if v >= 1_000:
        return f"{v/1_000:.0f}K"
    return str(int(v))


HIGHLIGHT_STYLES = {
    "flash_high": Style(),
    "flash_low": Style(),
    "week52_high": Style(color="white", bgcolor="rgb(20,83,45)"),
    "week52_low": Style(color="white", bgcolor="rgb(127,29,29)"),
    "yellow": Style(color="black", bgcolor="yellow"),
    "orange": Style(color="black", bgcolor="orange1"),
    "purple":       Style(color="white", bgcolor="purple"),
    "volume_spike": Style(color="black", bgcolor="rgb(244,114,182)"),
    "default":      Style(),
}


def load_highlight_config():
    path = _ROOT / "config" / "highlight.json"
    default = {
        "thresholds": {
            "consecutiveCount": 1,
            "significantPercentChange": 0.5,
            "volumeSpikeRatio": 2.0,
            "volumeSpikeWindow": 60,
        },
        "colors": {},
    }
    if not path.exists():
        return default
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return default


def save_highlight_config(config):
    path = _ROOT / "config" / "highlight.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(config, f, indent=2)


def compute_highlights(data, is_highs, week52_set, thresholds, suppress_yellow=False, volume_spikes=None):
    """Return highlight type for every entry in O(n) — no per-row scanning."""
    if not data:
        return []
    volume_spikes = volume_spikes or set()
    n = len(data)
    consec_threshold = thresholds.get("consecutiveCount", 1) + 1
    sig_pct = thresholds.get("significantPercentChange", 0.5)
    flash_type = "flash_high" if is_highs else "flash_low"
    week52_type = "week52_high" if is_highs else "week52_low"

    # Two-pass O(n) contiguous run-size: run_size[i] = length of the same-symbol
    # run that contains index i (both directions from i).
    run_end = [1] * n
    for i in range(1, n):
        if data[i]["symbol"] == data[i - 1]["symbol"]:
            run_end[i] = run_end[i - 1] + 1
    run_size = list(run_end)
    for i in range(n - 2, -1, -1):
        if data[i]["symbol"] == data[i + 1]["symbol"]:
            run_size[i] = run_size[i + 1]

    highlights = []
    last_pct: dict = {}  # nearest lower-index pct per symbol (for purple)
    for i, e in enumerate(data):
        sym = e["symbol"]
        pct = e.get("percentChange") or 0
        if i == 0:
            h = flash_type
        elif sym in week52_set:
            h = week52_type
        elif e.get("count") == 1 and not suppress_yellow:
            h = "yellow"
        elif run_size[i] >= consec_threshold:
            h = "orange"
        elif sym in last_pct and abs(pct - last_pct[sym]) > sig_pct:
            h = "purple"
        elif sym in volume_spikes:
            h = "volume_spike"
        else:
            h = "default"
        highlights.append(h)
        last_pct[sym] = pct
    return highlights


@dataclass
class SessionState:
    session_highs: list = field(default_factory=list)
    session_lows:  list = field(default_factory=list)
    prev_highs:    dict = field(default_factory=dict)
    prev_lows:     dict = field(default_factory=dict)
    prev_entries_highs: dict = field(default_factory=dict)
    prev_entries_lows:  dict = field(default_factory=dict)
    week52_highs: set = field(default_factory=set)
    week52_lows:  set = field(default_factory=set)


class HighLowTUI(App):
    CSS = """
    Screen {
        layout: vertical;
    }
    #header-row {
        height: 1;
        padding: 0 1;
        layout: horizontal;
    }
    #app-title {
        width: 1fr;
    }
    #ticker {
        height: 1;
        padding: 0 0;
    }
    #rate-bars {
        height: auto;
        padding: 0 0;
        margin: 0 0;
    }
    #tables-container {
        height: 1fr;
        layout: horizontal;
    }
    .table-box {
        width: 1fr;
        height: 1fr;
        border: solid cyan;
        margin: 0 0;
    }
    DataTable {
        height: 1fr;
    }
    #connection-status {
        width: auto;
        text-align: right;
    }
    """

    BINDINGS = [
        ("s", "settings", "Settings"),
        ("q", "quit", "Quit"),
        ("w", "watchlist_toggle", "Watchlist"),
        ("m", "show_movers", "Movers"),
        ("c", "show_chart", "Chart"),
    ]

    def __init__(
        self,
        provider=None,
        watchlist_symbols: set = set(),
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._provider = provider
        self._watchlist_symbols: set = watchlist_symbols
        self._show_watchlist_only: bool = False
        self._state = SessionState()
        self.last_state = {}
        self.session_highs = self._state.session_highs
        self.session_lows  = self._state.session_lows
        self.prev_highs    = self._state.prev_highs
        self.prev_lows     = self._state.prev_lows
        self.prev_entries_highs = self._state.prev_entries_highs
        self.prev_entries_lows  = self._state.prev_entries_lows
        self.week52_highs  = self._state.week52_highs
        self.week52_lows   = self._state.week52_lows
        self._bar_agg = BarAggregator(max_bars=120)
        self.volume_spikes: set = set()
        self.connection_status = "connecting"
        self.last_update_time = None
        self._highs_dirty = False
        self._lows_dirty  = False
        self.highlight_config = load_highlight_config()
        self._w_status = None
        self._w_rate_bars = None
        self._w_highs = None
        self._w_lows  = None
        self._w_ticker = None
        self._w_title = None
        self._w_watchlist_label = None
        self._w_movers_strip = None
        self._ticker_text    = Text("")
        self._ticker_doubled = Text("")
        self._ticker_offset  = 0
        self._stream_task = None
        self._start_time = time.time()
        self._movers_data: dict = {"gainers": [], "losers": [], "most_active": []}
        self._movers_task: Optional[asyncio.Task] = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="header-row"):
            yield Static("[bold]HighLow TUI[/]  [dim]s:Settings q:Quit w:Watch m:Movers[/]", id="app-title")
            yield Static("", id="watchlist-label")
            yield Static("● connecting", id="connection-status")
        yield Static("", id="ticker")
        yield Static(id="rate-bars")
        yield Static("", id="movers-strip")
        with Horizontal(id="tables-container"):
            with Vertical(classes="table-box"):
                yield Static("Session new lows", id="lows-label")
                yield DataTable(id="lows-table", cursor_type="row", zebra_stripes=True)
            with Vertical(classes="table-box"):
                yield Static("Session new highs", id="highs-label")
                yield DataTable(id="highs-table", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        self._w_status      = self.query_one("#connection-status", Static)
        self._w_watchlist_label = self.query_one("#watchlist-label", Static)
        self._w_ticker      = self.query_one("#ticker", Static)
        self._w_rate_bars   = self.query_one("#rate-bars", Static)
        self._w_movers_strip = self.query_one("#movers-strip", Static)
        self._w_highs       = self.query_one("#highs-table", DataTable)
        self._w_lows        = self.query_one("#lows-table", DataTable)
        for table in (self._w_highs, self._w_lows):
            table.add_column("Symbol", width=6)
            table.add_column("Count",  width=5)
            table.add_column("Price",  width=9)
            table.add_column("% Chg", width=8)
        self._refresh_watchlist_label()
        self.set_interval(1 / 12, self._scroll_ticker)
        self._stream_task = asyncio.create_task(self._data_loop())
        self._movers_task = asyncio.create_task(self._movers_poll())

    async def _data_loop(self) -> None:
        try:
            await self._provider.connect()
            self.connection_status = "connected"
            self._refresh_status()
            async for data in self._provider.stream():
                msg_type = data.get("type")
                if msg_type == "TRADE_UPDATE":
                    td = data.get("data", {})
                    self._bar_agg.on_trade(
                        symbol=td.get("symbol", ""),
                        price=td.get("price", 0),
                        size=td.get("size", 0),
                        timestamp=td.get("timestamp"),
                    )
                elif msg_type == "HIGHLOW_UPDATE":
                    self._apply_highlow_update(data.get("data", {}))
                    self.last_update_time = time.time()
                    self._refresh_ui()
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.connection_status = f"error: {e}"
            self._refresh_status()

    def _apply_highlow_update(self, data):
        if not data:
            return
        self.last_state = data
        new_highs = data.get("newHighs") or {}
        new_lows = data.get("newLows") or {}
        last_high = data.get("lastHigh") or {}
        last_low = data.get("lastLow") or {}
        percent_change = data.get("percentChange") or {}
        ts = time.time()

        # New high entries
        new_high_entries = []
        for symbol, count in new_highs.items():
            if count <= 0 or symbol not in last_high:
                continue
            if count <= self.prev_highs.get(symbol, 0):
                continue
            prev_entry = self.prev_entries_highs.get(symbol, {})
            new_high_entries.append({
                "symbol": symbol,
                "count": count,
                "timestamp": ts,
                "price": last_high[symbol],
                "percentChange": percent_change.get(symbol, 0.0),
                "prevCount": prev_entry.get("count", 0),
                "prevPercentChange": prev_entry.get("percentChange", 0),
            })
        for e in new_high_entries:
            self.session_highs.insert(0, e)
            self.prev_entries_highs[e["symbol"]] = {
                "count": e["count"],
                "percentChange": e["percentChange"],
                "timestamp": e["timestamp"],
            }
        self.prev_highs = dict(new_highs)
        self.session_highs = self.session_highs[:MAX_TABLE_ROWS]

        # New low entries
        new_low_entries = []
        for symbol, count in new_lows.items():
            if count <= 0 or symbol not in last_low:
                continue
            if count <= self.prev_lows.get(symbol, 0):
                continue
            prev_entry = self.prev_entries_lows.get(symbol, {})
            new_low_entries.append({
                "symbol": symbol,
                "count": count,
                "timestamp": ts,
                "price": last_low[symbol],
                "percentChange": percent_change.get(symbol, 0.0),
                "prevCount": prev_entry.get("count", 0),
                "prevPercentChange": prev_entry.get("percentChange", 0),
            })
        for e in new_low_entries:
            self.session_lows.insert(0, e)
            self.prev_entries_lows[e["symbol"]] = {
                "count": e["count"],
                "percentChange": e["percentChange"],
                "timestamp": e["timestamp"],
            }
        self.prev_lows = dict(new_lows)
        self.session_lows = self.session_lows[:MAX_TABLE_ROWS]

        self.week52_highs = set(data.get("week52Highs") or [])
        self.week52_lows = set(data.get("week52Lows") or [])
        spike_ratio = self.highlight_config.get("thresholds", {}).get("volumeSpikeRatio", 2.0)
        self.volume_spikes = {
            sym for sym, ratio in (data.get("volumeSpikes") or {}).items()
            if ratio >= spike_ratio
        }
        self._highs_dirty = len(new_high_entries) > 0
        self._lows_dirty = len(new_low_entries) > 0

    def _refresh_status(self):
        dot = "[green]●[/green]" if self.connection_status == "connected" else "[red]●[/red]"
        name = self._provider.get_metadata()["name"]
        self._w_status.update(f"{dot} [dim]{name}[/dim]  {self.connection_status}")

    def _refresh_watchlist_label(self):
        if self._watchlist_symbols:
            n = len(self._watchlist_symbols)
            tag = " [yellow]★[/] " if self._show_watchlist_only else f" [dim]wl:{n}[/dim] "
            self._w_watchlist_label.update(tag)
        else:
            self._w_watchlist_label.update("")

    def action_watchlist_toggle(self) -> None:
        """Toggle watchlist-only filter on/off."""
        if not self._watchlist_symbols:
            self.notify("No watchlist loaded. Use --watchlist NAME to load one.", title="Watchlist", timeout=3)
            return
        self._show_watchlist_only = not self._show_watchlist_only
        self._highs_dirty = True
        self._lows_dirty = True
        self._refresh_watchlist_label()
        self._refresh_ui()

    def action_show_movers(self) -> None:
        """Push the MoversScreen overlay."""
        self.push_screen(
            MoversScreen(
                movers_data=self._movers_data,
                provider=self._provider,
            )
        )

    def action_show_chart(self) -> None:
        """Push the ChartScreen."""
        symbols = self._bar_agg.all_symbols() or getattr(self._provider, "symbols", ["SPY"])
        self.push_screen(ChartScreen(bar_agg=self._bar_agg, symbols=symbols))

    async def _movers_poll(self) -> None:
        """Background task: poll Massive REST for gainers/losers/most-active every 30s."""
        try:
            while True:
                await asyncio.sleep(30)
                data = await self._fetch_movers()
                if data:
                    self._movers_data.update(data)
        except asyncio.CancelledError:
            pass
        except Exception:
            pass  # silent — movers polling is best-effort

    async def _fetch_movers(self) -> dict:
        """Fetch gainers, losers, and most-active from Massive REST."""
        try:
            from massive.rest import SnapshotClient
            api_key = getattr(self._provider, "api_key", None) or os.getenv("MASSIVE_API_KEY", "").strip()
            if not api_key:
                return {}
            rest = SnapshotClient(
                api_key=api_key,
                connect_timeout=5, read_timeout=15,
                num_pools=1, retries=1,
                base="https://api.massive.com",
                pagination=False, verbose=False, trace=False,
            )
            gainers_raw = rest.get_snapshot_direction("stocks", "gainers", include_otc=False)
            losers_raw = rest.get_snapshot_direction("stocks", "losers", include_otc=False)
            active_raw = list(rest.list_universal_snapshots(
                type="stocks",
                sort="volume",
                order="desc",
                limit=20,
            ))
            return {
                "gainers": self._snapshots_to_rows(gainers_raw),
                "losers": self._snapshots_to_rows(losers_raw),
                "most_active": self._universal_to_rows(active_raw),
            }
        except Exception:
            return {}

    @staticmethod
    def _snapshots_to_rows(snapshots: list) -> list:
        rows = []
        for s in (snapshots or []):
            ticker = getattr(s, "ticker", "") or ""
            chg = getattr(s, "todays_change_percent", None) or getattr(s, "todays_change", 0)
            if isinstance(chg, str):
                try:
                    chg = float(chg)
                except (ValueError, TypeError):
                    chg = 0.0
            rows.append({
                "symbol": ticker,
                "price": getattr(s, "last_trade", None) and (getattr(s.last_trade, "price", None) or 0) or 0,
                "change_pct": round(float(chg), 2) if chg else 0.0,
                "volume": getattr(s, "day", None) and (getattr(s.day, "volume", None) or 0) or 0,
            })
        return rows[:20]

    @staticmethod
    def _universal_to_rows(snapshots: list) -> list:
        rows = []
        for s in (snapshots or []):
            ticker = getattr(s, "ticker", "") or ""
            day = getattr(s, "day", None)
            last = getattr(s, "last_trade", None)
            rows.append({
                "symbol": ticker,
                "price": getattr(last, "price", 0) if last else 0,
                "change_pct": getattr(s, "todays_change_percent", 0) or 0,
                "volume": getattr(day, "volume", 0) if day else 0,
            })
        return rows[:20]

    def _scroll_ticker(self) -> None:
        n = len(self._ticker_text)
        if not n:
            return
        w = self._w_ticker.size.width or 80
        self._w_ticker.update(self._ticker_doubled[self._ticker_offset : self._ticker_offset + w])
        self._ticker_offset = (self._ticker_offset + 1) % n

    def _build_ticker_text(self) -> None:
        t = Text()
        for e in self.session_highs[:25]:
            pct = e.get("percentChange") or 0
            t.append(f"  {e['symbol']} ▲{e['price']:.2f} ({pct:+.2f}%)  ", style="green")
        for e in self.session_lows[:25]:
            pct = e.get("percentChange") or 0
            t.append(f"  {e['symbol']} ▼{e['price']:.2f} ({pct:+.2f}%)  ", style="red")
        if not len(t):
            t.append("  Waiting for data...  ", style="dim")
        self._ticker_text = t
        self._ticker_doubled = t + t
        self._ticker_offset = min(self._ticker_offset, max(1, len(t)) - 1)

    @staticmethod
    def _render_rate_bars(high_counts: dict, low_counts: dict, width: int) -> str:
        max_val = max(
            max((high_counts.get(t, 0) for t in RATE_TIMEFRAMES), default=1),
            max((low_counts.get(t, 0) for t in RATE_TIMEFRAMES), default=1),
            1,
        )
        # Fixed non-bar chars per line: count(3) + sp(1) + bar + sp(1) + label(3) + sp(1) + bar + sp(1) + count(3) = 13
        bar_w = max(4, (width - 13) // 2)
        lines = [f"[dim]{'Lows':>{bar_w + 4}}  Highs[/dim]"]
        for tf in RATE_TIMEFRAMES:
            lc = low_counts.get(tf, 0)
            hc = high_counts.get(tf, 0)
            l_bar = make_bar(lc, max_val, bar_w, reverse=True)
            h_bar = make_bar(hc, max_val, bar_w)
            lines.append(
                f"[dim]{lc:>3d}[/dim] [red]{l_bar}[/red] [dim]{tf:>3s}[/dim] [green]{h_bar}[/green] [dim]{hc:<3d}[/dim]"
            )
        return "\n".join(lines)

    def _build_table(self, table, entries, is_highs, week52_set, thresholds, prefix, suppress_yellow=False, volume_spikes=None):
        table.clear()
        highlights = compute_highlights(entries, is_highs, week52_set, thresholds, suppress_yellow=suppress_yellow, volume_spikes=volume_spikes)
        for i, (e, h) in enumerate(zip(entries, highlights)):
            style = HIGHLIGHT_STYLES.get(h, HIGHLIGHT_STYLES["default"])
            sym = e["symbol"]
            is_wl = sym in self._watchlist_symbols
            sym_disp = f"{'★' if is_wl else ' '}{sym:<5}"
            pct = e.get("percentChange") or 0
            sign = "+" if pct >= 0 else ""
            pct_style = style + Style(color="green" if pct >= 0 else "red")
            wl_style = style + Style(bold=True) if is_wl else style
            table.add_row(
                Text(sym_disp, style=wl_style),
                Text(f"{e['count']:>5}", style=style),
                Text(f"{e.get('price', 0):>9.2f}", style=style),
                Text(f"{sign}{pct:.2f}%".rjust(8), style=pct_style),
                key=f"{prefix}_{i}_{sym}",
            )

    def _render_movers_strip(self) -> str:
        """Compact one-line gainers/losers/most-active strip."""
        parts = []
        gainers = self._movers_data.get("gainers", [])[:3]
        losers = self._movers_data.get("losers", [])[:3]
        active = self._movers_data.get("most_active", [])[:2]

        if gainers:
            g_text = "  ".join(
                f"[green]▲{r['symbol']} {r['change_pct']:+.1f}%[/]"
                for r in gainers if r.get("change_pct", 0) != 0
            )
            if g_text:
                parts.append(f"[bold]Gainers:[/] {g_text}")
        if losers:
            l_text = "  ".join(
                f"[red]▼{r['symbol']} {r['change_pct']:+.1f}%[/]"
                for r in losers if r.get("change_pct", 0) != 0
            )
            if l_text:
                parts.append(f"[bold]Losers:[/] {l_text}")
        if active:
            a_text = "  ".join(
                f"[cyan]{r['symbol']}[/] [dim]{_fmt_vol(r.get('volume', 0))} {r.get('change_pct', 0):+.1f}%[/]"
                for r in active
            )
            if a_text:
                parts.append(f"[bold]Hot:[/] {a_text}")
        if not parts:
            return ""  # no movers data yet — hide the row
        return "   ".join(parts)

    def _refresh_ui(self):
        self._refresh_status()
        self._refresh_watchlist_label()
        # Rate bars
        high_counts = self.last_state.get("highCounts") or {}
        low_counts = self.last_state.get("lowCounts") or {}
        bar_width = self._w_rate_bars.size.width or 80
        self._w_rate_bars.update(self._render_rate_bars(high_counts, low_counts, bar_width))
        # Movers strip
        strip = self._render_movers_strip()
        self._w_movers_strip.update(strip)

        thresholds = self.highlight_config.get("thresholds", {})

        if self._highs_dirty or self._lows_dirty:
            self._build_ticker_text()

        suppress = time.time() - self._start_time < 300
        if self._highs_dirty:
            entries = self._filter_watchlist(self.session_highs) if self._show_watchlist_only else self.session_highs
            self._build_table(self._w_highs, entries, True,  self.week52_highs, thresholds, "h", suppress_yellow=suppress, volume_spikes=self.volume_spikes)
            self._highs_dirty = False

        if self._lows_dirty:
            entries = self._filter_watchlist(self.session_lows) if self._show_watchlist_only else self.session_lows
            self._build_table(self._w_lows,  entries,  False, self.week52_lows,  thresholds, "l", suppress_yellow=suppress, volume_spikes=self.volume_spikes)
            self._lows_dirty = False

    def _filter_watchlist(self, entries: list) -> list:
        """Filter entries to only include watchlist symbols."""
        if not self._watchlist_symbols:
            return entries
        return [e for e in entries if e.get("symbol", "").upper() in self._watchlist_symbols]

    def action_settings(self) -> None:
        self.push_screen(SettingsScreen(self.highlight_config, self._on_settings_save))

    def _on_settings_save(self, config):
        self.highlight_config = config
        save_highlight_config(config)
        self._refresh_ui()




class SettingsScreen(Screen):
    def __init__(self, initial_config, on_save, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial_config = initial_config
        self.on_save_cb = on_save

    def compose(self) -> ComposeResult:
        t = self.initial_config.get("thresholds", {})
        yield Static("[bold]Highlight settings[/] (edit config/highlight.json for colors)")
        yield Static(f"Consecutive count (orange): {t.get('consecutiveCount', 1)}")
        yield Static(f"Significant % change (purple): {t.get('significantPercentChange', 0.5)}")
        yield Static("\n[dim]Close with Escape. Edit config/highlight.json and press s again to reload.[/]")
        yield Button("Close", variant="primary", id="close-btn")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "close-btn":
            try:
                cfg = load_highlight_config()
                if self.on_save_cb:
                    self.on_save_cb(cfg)
            except Exception:
                pass
            self.dismiss()


_CSS_OPTIONS = """
Screen {
    layout: vertical;
}
#options-header {
    height: 1;
    padding: 0 1;
    layout: horizontal;
}
#options-title {
    width: 1fr;
}
#options-status {
    width: auto;
    text-align: right;
}
#options-summary {
    height: 3;
    padding: 0 1;
}
#options-notable-label {
    height: 1;
    padding: 0 1;
}
DataTable {
    height: 1fr;
}
.options-table-box {
    width: 1fr;
    height: 1fr;
    border: solid cyan;
    margin: 0 0;
}
#options-tables {
    height: 1fr;
    layout: horizontal;
}
"""


def _format_short(expiry: str, strike: float, ctype: str) -> str:
    """Short readable string: '26/05/30 550C'."""
    d = expiry.replace("-", "/")[2:]  # YY/MM/DD
    prefix = "C" if ctype[0].upper() == "C" else "P"
    return f"{d} {strike:g}{prefix}"


_CSS_MOVERS = """
Screen {
    layout: vertical;
}
#movers-header {
    height: 1;
    padding: 0 1;
    layout: horizontal;
}
#movers-title {
    width: 1fr;
}
#movers-subtitle {
    width: auto;
    text-align: right;
}
DataTable {
    height: 1fr;
}
.movers-table-box {
    width: 1fr;
    height: 1fr;
    border: solid cyan;
    margin: 0 0;
}
#movers-tables {
    height: 1fr;
    layout: horizontal;
}
.movers-table-label {
    height: 1;
    padding: 0 1;
}
"""


class MoversScreen(Screen):
    """Overlay showing gainers, losers, and most active from Massive REST."""

    BINDINGS = [("m", "dismiss", "Close"), ("escape", "dismiss", "Close")]

    def __init__(self, movers_data: dict, provider=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._data = movers_data
        self._provider = provider
        self._timer = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="movers-header"):
            yield Static("[bold]Market Movers[/]  [dim]m/Escape: Close[/]", id="movers-title")
            yield Static("REST snapshots, updated every 30s", id="movers-subtitle")
        with Horizontal(id="movers-tables"):
            for label, uid in [("Top Gainers", "gainers"), ("Top Losers", "losers"), ("Most Active", "most_active")]:
                with Vertical(classes="movers-table-box"):
                    yield Static(f"[bold]{label}[/]", classes="movers-table-label")
                    yield DataTable(id=f"movers-{uid}", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        for uid in ("gainers", "losers", "most_active"):
            tbl = self.query_one(f"#movers-{uid}", DataTable)
            tbl.add_column("Symbol", width=7)
            tbl.add_column("Price", width=9)
            tbl.add_column("Chg %", width=8)
            tbl.add_column("Volume", width=11)
            self._fill_table(tbl, self._data.get(uid, []))
        self._timer = self.set_interval(30, self._refresh_from_parent)

    def _refresh_from_parent(self) -> None:
        """Re-read movers data from the parent app's cached data."""
        parent = self.app
        if hasattr(parent, "_movers_data"):
            self._data = parent._movers_data
            for uid in ("gainers", "losers", "most_active"):
                tbl = self.query_one(f"#movers-{uid}", DataTable)
                self._fill_table(tbl, self._data.get(uid, []))

    @staticmethod
    def _fill_table(table: DataTable, rows: list) -> None:
        table.clear()
        for r in (rows or []):
            sym = r.get("symbol", "")
            price = r.get("price", 0)
            chg = r.get("change_pct", 0)
            vol = r.get("volume", 0)
            try:
                price_f = float(price)
                chg_f = float(chg)
                vol_f = float(vol)
            except (TypeError, ValueError):
                continue
            chg_style = "green" if chg_f >= 0 else "red"
            table.add_row(
                Text(sym, style="bold"),
                f"{price_f:.2f}" if price_f else "-",
                Text(f"{chg_f:+.2f}%", style=chg_style),
                _fmt_vol(vol_f),
                key=f"{uid}_{sym}",
            )


_CSS_CHART = """
Screen {
    layout: vertical;
}
#chart-header {
    height: 1;
    layout: horizontal;
    padding: 0 1;
}
#chart-title {
    width: 1fr;
}
#chart-status {
    width: auto;
    text-align: right;
}
#chart-plot {
    height: 1fr;
    padding: 0 1;
}
#chart-nav {
    height: 1;
    layout: horizontal;
    padding: 0 1;
}
#chart-tfs {
    width: 1fr;
    layout: horizontal;
}
.chart-tf {
    width: auto;
    padding: 0 1;
}
.chart-tf-active {
    width: auto;
    padding: 0 1;
    background: $accent;
    color: $text;
}
#chart-arrows {
    width: auto;
    text-align: right;
}
"""


class ChartScreen(Screen):
    """Candlestick chart screen using Plotext via PlotextPlot widget."""

    BINDINGS = [
        ("c", "dismiss", "Close"),
        ("escape", "dismiss", "Close"),
        ("left", "prev_symbol", "◀"),
        ("right", "next_symbol", "▶"),
        ("1", "tf_1m", "1m"),
        ("2", "tf_2m", "2m"),
        ("3", "tf_3m", "3m"),
        ("4", "tf_5m", "5m"),
        ("5", "tf_15m", "15m"),
        ("6", "tf_30m", "30m"),
        ("7", "tf_1h", "1h"),
        ("8", "tf_4h", "4h"),
    ]

    def __init__(self, bar_agg: BarAggregator, symbols: list, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._bar_agg = bar_agg
        self._symbols = list(symbols) if symbols else ["SPY"]
        self._sym_idx = 0
        self._tf_idx = 0
        self._refresh_timer = None

    @property
    def _current_symbol(self) -> str:
        return self._symbols[self._sym_idx] if self._symbols else "SPY"

    @property
    def _current_tf(self) -> tuple:
        return TIMEFRAMES[self._tf_idx]

    def compose(self) -> ComposeResult:
        from textual_plotext import PlotextPlot
        yield Header(show_clock=True)
        with Horizontal(id="chart-header"):
            yield Static(id="chart-title")
            yield Static("●", id="chart-status")
        yield PlotextPlot(id="chart-plot")
        with Horizontal(id="chart-nav"):
            yield Static(id="chart-tfs")
            yield Static(id="chart-arrows")
        yield Footer()

    def on_mount(self) -> None:
        self._refresh_timer = self.set_interval(2.0, self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        self._render_title()
        self._render_chart()
        self._render_nav()

    def _render_title(self) -> None:
        sym = self._current_symbol
        tf_label, tf_sec = self._current_tf
        n_bars = len(self._bar_agg.get_bars(sym, tf_sec))
        title = self.query_one("#chart-title", Static)
        title.update(
            f"[bold]{sym}[/]  [cyan]{tf_label}[/]  "
            f"[dim]{n_bars} bars[/]  "
            "[dim]◀▶ sym  1-8 tf  c:close[/]"
        )

    def _render_chart(self) -> None:
        from textual_plotext import PlotextPlot
        from datetime import datetime
        plot = self.query_one(PlotextPlot)
        plt = plot.plt
        plt.clf()

        sym = self._current_symbol
        _, tf_sec = self._current_tf
        bars = self._bar_agg.get_bars(sym, tf_sec, limit=80)

        if len(bars) < 2:
            plt.title(f"{sym} — collecting bars...")
            return

        # Build Plotext dict format + formatted date strings
        data = {"Open": [], "Close": [], "High": [], "Low": []}
        dates = []
        for b in bars:
            data["Open"].append(b.open)
            data["Close"].append(b.close)
            data["High"].append(b.high)
            data["Low"].append(b.low)
            dates.append(f'{datetime.fromtimestamp(b.timestamp):%H:%M}')

        plt.candlestick(dates, data, colors=["green", "red"])
        plt.title(f"{sym} — {TIMEFRAMES[self._tf_idx][0]}")

        # Force full re-render
        plot._layout_cache.clear()
        plot.refresh()

    def _render_nav(self) -> None:
        tf_widget = self.query_one("#chart-tfs", Static)
        parts = []
        for idx, (label, _) in enumerate(TIMEFRAMES):
            if idx == self._tf_idx:
                parts.append(f"[black on green] {label} [/]")
            else:
                parts.append(f"[dim]{label}[/]")
        tf_widget.update("  ".join(parts))

        arrows = self.query_one("#chart-arrows", Static)
        total = len(self._symbols)
        sym = self._current_symbol
        arrows.update(f"[dim]◀ {sym} ({self._sym_idx+1}/{total}) ▶[/dim]")

    def action_prev_symbol(self) -> None:
        if self._symbols:
            self._sym_idx = (self._sym_idx - 1) % len(self._symbols)
            self._refresh()

    def action_next_symbol(self) -> None:
        if self._symbols:
            self._sym_idx = (self._sym_idx + 1) % len(self._symbols)
            self._refresh()

    def _set_tf(self, idx):
        if 0 <= idx < len(TIMEFRAMES):
            self._tf_idx = idx
            self._refresh()

    def action_tf_1m(self): self._set_tf(0)
    def action_tf_2m(self): self._set_tf(1)
    def action_tf_3m(self): self._set_tf(2)
    def action_tf_5m(self): self._set_tf(3)
    def action_tf_15m(self): self._set_tf(4)
    def action_tf_30m(self): self._set_tf(5)
    def action_tf_1h(self): self._set_tf(6)
    def action_tf_4h(self): self._set_tf(7)


_CSS_WATCH = """
Screen {
    layout: grid;
    grid-size: 2 2;
    grid-gutter: 1 1;
}
.watch-quad {
    border: solid $border;
    padding: 0 1;
    height: 100%;
    layout: vertical;
}
.watch-quad:focus {
    border: solid $accent;
    background: $boost;
}
.watch-text {
    height: 3;
    min-height: 3;
}
.watch-chart {
    height: 1fr;
}
#watch-header {
    height: 1;
    layout: horizontal;
    padding: 0 1;
    column-span: 2;
}
#watch-title {
    width: 1fr;
}
#watch-status {
    width: auto;
    text-align: right;
}
"""


class FuturesWatchTUI(App):
    """2×2 grid futures watch: ES, NQ, GC, CL."""

    CSS = _CSS_WATCH
    BINDINGS = [("q", "quit", "Quit"), ("tab", "next_quadrant", "Next")]

    SYMBOLS = ["ES", "NQ", "GC", "CL"]

    def __init__(self, provider=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._provider = provider
        self._data: dict = {}
        self._w_quads: dict = {}
        self._w_texts: dict = {}
        self._w_charts: dict = {}
        self._w_status = None
        self._quad_order = []
        self._quad_idx = 0
        self._stream_task = None
        self._refresh_timer = None
        self.connection_status = "connecting"
        self._start_time = time.time()
        self._bar_agg = BarAggregator(max_bars=100)

    def compose(self) -> ComposeResult:
        from textual_plotext import PlotextPlot
        yield Header(show_clock=True)
        with Horizontal(id="watch-header"):
            yield Static("[bold]Futures Watch[/]  [dim]Tab: cycle  q: Quit[/]", id="watch-title")
            yield Static("● connecting", id="watch-status")
        for sym in self.SYMBOLS:
            with Vertical(id=f"quad-{sym}", classes="watch-quad"):
                yield Static(id=f"quad-text-{sym}", classes="watch-text")
                yield PlotextPlot(id=f"quad-chart-{sym}", classes="watch-chart")

    def on_mount(self) -> None:
        from textual_plotext import PlotextPlot
        self._w_status = self.query_one("#watch-status", Static)
        for sym in self.SYMBOLS:
            q = self.query_one(f"#quad-{sym}", Vertical)
            q.can_focus = True
            self._w_quads[sym] = q
            self._w_texts[sym] = self.query_one(f"#quad-text-{sym}", Static)
            self._w_charts[sym] = self.query_one(f"#quad-chart-{sym}", PlotextPlot)
            self._quad_order.append(sym)
            self._data[sym] = {
                "price": 0.0, "change": 0.0, "change_pct": 0.0,
                "high": 0.0, "low": float("inf"),
                "volume": 0.0, "ref_price": None,
                "updated": 0.0,
            }
        self._refresh_timer = self.set_interval(2.0, self._refresh_charts)
        self._stream_task = asyncio.create_task(self._data_loop())
        self._refresh_status()

    async def _data_loop(self) -> None:
        try:
            await self._provider.connect()
            self.connection_status = "connected"
            self._refresh_status()
            async for msg in self._provider.stream():
                if msg.get("type") == "TRADE_UPDATE":
                    data = msg.get("data", {})
                    self._bar_agg.on_trade(
                        data.get("symbol", ""),
                        data.get("price", 0),
                        data.get("size", 0),
                        data.get("timestamp"),
                    )
                    self._apply_trade(data)
                elif msg.get("type") == "HIGHLOW_UPDATE":
                    self._apply_highlow(msg.get("data", {}))
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.connection_status = f"error: {e}"
            self._refresh_status()

    def _apply_trade(self, data: dict) -> None:
        sym = data.get("symbol", "")
        price = data.get("price", 0)
        size = data.get("size", 0)
        if sym not in self._data or not price:
            return
        d = self._data[sym]
        if d["ref_price"] is None:
            d["ref_price"] = price
        d["price"] = price
        d["change"] = price - d["ref_price"]
        d["change_pct"] = (d["change"] / d["ref_price"] * 100) if d["ref_price"] else 0.0
        if price > d["high"]:
            d["high"] = price
        if price < d["low"]:
            d["low"] = price
        d["volume"] += size
        d["updated"] = time.time()
        self._update_quadrant(sym)

    def _apply_highlow(self, data: dict) -> None:
        for sym in self.SYMBOLS:
            d = self._data.get(sym)
            if not d:
                continue
            lh = (data.get("lastHigh") or {}).get(sym)
            ll = (data.get("lastLow") or {}).get(sym)
            pct = (data.get("percentChange") or {}).get(sym)
            if lh and lh > d["high"]:
                d["high"] = lh
            if ll and (ll < d["low"] or d["low"] == float("inf")):
                d["low"] = ll
            if pct is not None:
                d["change_pct"] = pct
                ref = d["ref_price"] or 1
                d["change"] = (pct / 100.0) * ref
            self._update_quadrant(sym)

    def _update_quadrant(self, sym: str) -> None:
        from rich.text import Text
        w = self._w_texts.get(sym)
        if not w:
            return
        d = self._data.get(sym)
        if not d or d["price"] == 0:
            w.update(Text("[dim]Waiting for data...[/]", "dim"))
            return

        price = d["price"]
        change = d["change"]
        cp = d["change_pct"]
        high = d["high"]
        low = d["low"] if d["low"] != float("inf") else price
        vol = d["volume"]

        col = "green" if change >= 0 else "red"
        arrow = "▲" if change >= 0 else "▼"

        p_str = f"${price:,.2f}"
        c_str = f"{arrow} {change:+.2f}  ({cp:+.2f}%)"
        h_str = f"H  ${high:,.2f}"
        l_str = f"L  ${low:,.2f}" if low < float("inf") else "L  —"
        v_str = f"Vol {_fmt_vol(vol)}"

        # Two-line layout: price+change on top row, high+low+vol on bottom
        text = Text()
        text.append(f"{p_str}", style=f"bold {col}")             # price
        text.append("\n")
        text.append(c_str, style=col)                             # change
        text.append(f"  {h_str}  {v_str}  {l_str}", style="dim")  # high + low + vol
        w.update(text)

    def _refresh_charts(self) -> None:
        """Periodic chart refresh for all symbols (2s timer)."""
        for sym in self.SYMBOLS:
            self._update_quadrant_chart(sym)

    def _update_quadrant_chart(self, sym: str) -> None:
        """Render mini candlestick chart for a symbol."""
        from datetime import datetime
        plot = self._w_charts.get(sym)
        if not plot:
            return
        plt = plot.plt
        plt.clf()

        bars = self._bar_agg.get_bars(sym, 300, limit=25)  # 5m bars, last 25
        if len(bars) < 2:
            # Not enough bars yet — show placeholder
            d = self._data.get(sym)
            if d and d["price"]:
                plt.title(f"{sym} — collecting bars...")
            else:
                plt.clf()
            return

        dates = [datetime.fromtimestamp(b.timestamp).strftime("%H:%M") for b in bars]
        data = {
            "Open": [b.open for b in bars],
            "Close": [b.close for b in bars],
            "High": [b.high for b in bars],
            "Low": [b.low for b in bars],
        }

        lo = min(b.low for b in bars)
        hi = max(b.high for b in bars)
        pad = (hi - lo) * 0.05 if hi > lo else hi * 0.01
        plt.ylim(lo - pad, hi + pad)

        plt.candlestick(dates, data, colors=["green", "red"])
        plt.axis(False)

    def _refresh_status(self) -> None:
        dot = "[green]●[/green]" if self.connection_status == "connected" else "[red]●[/red]"
        name = self._provider.get_metadata()["name"] if self._provider else "?"
        self._w_status.update(f"{dot} [dim]{name}[/dim]  {self.connection_status}")

    def action_next_quadrant(self) -> None:
        n = len(self._quad_order)
        if n == 0:
            return
        self._quad_idx = (self._quad_idx + 1) % n
        sym = self._quad_order[self._quad_idx]
        w = self._w_quads.get(sym)
        if w:
            w.focus()


class OptionsFlowTUI(App):
    """TUI for real-time SPY options flow."""

    CSS = _CSS_OPTIONS
    BINDINGS = [("q", "quit", "Quit")]

    def __init__(self, provider=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._provider = provider
        self._stream_task = None
        self._summary = {
            "call_premium": 0.0, "put_premium": 0.0,
            "put_call_ratio": 0.0, "total_premium": 0.0,
            "call_trades": 0, "put_trades": 0,
            "call_contracts": 0, "put_contracts": 0,
            "total_contracts": 0, "contracts_count": 0,
            "notable_trades": [],
        }
        self._recent_trades: list = []
        self.connection_status = "connecting"

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="options-header"):
            yield Static("[bold]Options Flow[/]  [dim]q: Quit[/]", id="options-title")
            yield Static("● connecting", id="options-status")
        yield Static(id="options-summary")
        yield Static("[bold]Notable trades[/]", id="options-notable-label")
        with Horizontal(id="options-tables"):
            with Vertical(classes="options-table-box"):
                yield Static("Recent Flow Tape", id="tape-label")
                yield DataTable(id="tape-table", cursor_type="row", zebra_stripes=True)
            with Vertical(classes="options-table-box"):
                yield Static("Top Premium", id="top-label")
                yield DataTable(id="top-table", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        self._w_status = self.query_one("#options-status", Static)
        self._w_summary = self.query_one("#options-summary", Static)
        self._w_tape = self.query_one("#tape-table", DataTable)
        self._w_top = self.query_one("#top-table", DataTable)
        for tbl in (self._w_tape, self._w_top):
            tbl.add_column("Symbol", width=13)
            tbl.add_column("Type", width=4)
            tbl.add_column("Premium", width=11)
            tbl.add_column("Size", width=5)
            tbl.add_column("Price", width=7)
        self._stream_task = asyncio.create_task(self._data_loop())

    async def _data_loop(self) -> None:
        try:
            meta = self._provider.get_metadata()
            await self._provider.connect()
            self.connection_status = "connected"
            self._refresh_status()
            async for msg in self._provider.stream():
                if msg.get("type") == "OPTIONS_FLOW_TRADE":
                    self._apply_trade(msg.get("data", {}))
                elif msg.get("type") == "OPTIONS_FLOW_SUMMARY":
                    self._apply_summary(msg.get("data", {}))
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.connection_status = f"error: {e}"
            self._refresh_status()

    def _apply_trade(self, data: dict) -> None:
        event = data.get("event") or {}
        summary = data.get("summary") or {}
        if summary:
            self._summary.update(summary)
        if not event:
            return

        short = _format_short(event.get("expiry", ""), event.get("strike", 0), event.get("contract_type", ""))

        # Color premium green for puts (bearish flow), red for calls (bullish flow)
        ctype = event.get("contract_type", "")
        if ctype == "put":
            tag = "PUT"
            prem_style = "green"
        else:
            tag = "CALL"
            prem_style = "red"

        premium = event.get("premium", 0)
        prem_str = f"${premium:,.0f}" if premium >= 1000 else f"${premium:.0f}"

        self._recent_trades.insert(0, {
            "short": short,
            "tag": tag,
            "prem_str": prem_str,
            "prem_style": prem_style,
            "size": str(event.get("size", 0)),
            "price": f"{event.get('price', 0):.2f}",
            "raw": premium,
        })
        if len(self._recent_trades) > 50:
            self._recent_trades = self._recent_trades[:50]
        self._refresh_ui()

    def _apply_summary(self, data: dict) -> None:
        if data:
            self._summary.update(data)
        self._refresh_status()

    def _refresh_status(self):
        dot = "[green]●[/green]" if self.connection_status == "connected" else "[red]●[/red]"
        meta = self._provider.get_metadata()
        self._w_status.update(f"{dot} [dim]{meta['name']}[/dim]  {self.connection_status}")

    def _refresh_ui(self):
        s = self._summary
        lines = []
        cp = s.get("call_premium", 0)
        pp = s.get("put_premium", 0)
        total = s.get("total_premium", 0)
        pcr = s.get("put_call_ratio", 0)
        ct = s.get("call_trades", 0)
        pt = s.get("put_trades", 0)
        ccon = s.get("call_contracts", 0)
        pcon = s.get("put_contracts", 0)

        lines.append(
            f"Call Premium: [red]${cp:,.0f}[/red]  "
            f"Put Premium: [green]${pp:,.0f}[/green]  "
            f"Total: [bold]${total:,.0f}[/bold]  "
            f"P/C Ratio: [bold]{pcr}[/bold]"
        )
        lines.append(
            f"Call Trades: [red]{ct}[/red] ({ccon:,} ctx)  "
            f"Put Trades: [green]{pt}[/green] ({pcon:,} ctx)"
        )
        self._w_summary.update("\n".join(lines))

        # Notable trades table ─ top premium
        top_table = self._w_top
        top_table.clear()
        for nt in s.get("notable_trades", []):
            short = _format_short(nt.get("expiry", ""), nt.get("strike", 0), nt.get("contract_type", ""))
            ctype = nt.get("contract_type", "")
            tag = "PUT" if ctype == "put" else "CALL"
            prem_style = "green" if ctype == "put" else "red"
            premium = nt.get("premium", 0)
            prem_str = f"${premium:,.0f}" if premium >= 1000 else f"{premium:.0f}"
            top_table.add_row(
                Text(short, style=prem_style),
                Text(tag, style=prem_style),
                Text(prem_str, style=prem_style),
                str(nt.get("size", "")),
                "",
                key=f"top_{short}",
            )

        # Recent flow tape
        tape_table = self._w_tape
        tape_table.clear()
        for t in self._recent_trades[:20]:
            tape_table.add_row(
                Text(t["short"], style=t["prem_style"]),
                Text(t["tag"], style=t["prem_style"]),
                Text(t["prem_str"], style=t["prem_style"]),
                t["size"],
                t["price"],
                key=f"tape_{t['short']}_{id(t)}",
            )

    def action_settings(self) -> None:
        pass


def main():
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=_ROOT / ".env")

    import argparse
    parser = argparse.ArgumentParser(description="HighLow Ticker TUI")
    parser.add_argument(
        "--futures",
        action="store_true",
        help="Stream futures data (default: equities via Massive)",
    )
    parser.add_argument(
        "--options",
        action="store_true",
        help="Stream SPY options flow (overrides --futures)",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="2×2 futures watch grid: ES, NQ, GC, CL",
    )
    parser.add_argument(
        "--watchlist",
        type=str,
        default="",
        help="Load a named watchlist from ~/.highlowticker/watchlists/{NAME}.json",
    )
    args = parser.parse_args()

    api_key = os.getenv("MASSIVE_API_KEY", "").strip()
    if not api_key:
        print("[HighlowTicker] MASSIVE_API_KEY required", file=sys.stderr)
        sys.exit(1)

    if args.watch:
        from providers.massive_provider import MassiveProvider
        symbols = _load_symbols("watch.json")
        provider = MassiveProvider(api_key, symbols, market="futures")
        app = FuturesWatchTUI(provider=provider)
    elif args.options:
        from providers.options_provider import OptionsFlowProvider

        provider = OptionsFlowProvider(api_key, symbol="SPY")
        app = OptionsFlowTUI(provider=provider)
    elif args.futures:
        from providers.massive_provider import MassiveProvider
        from core.provider_loader import ProviderLoadError

        symbols = _load_symbols("futures.json")
        provider = MassiveProvider(api_key, symbols, market="futures")
        app = HighLowTUI(provider=provider, watchlist_symbols=set())
    else:
        from core.provider_loader import load_equity_provider, ProviderLoadError

        if args.watchlist:
            symbols = _load_symbols(watchlist=args.watchlist)
            provider = MassiveProvider(api_key, symbols)
            watchlist_set = set(s.upper() for s in symbols)
        else:
            symbols = _load_symbols()
            try:
                provider = load_equity_provider("massive", symbols)
            except ProviderLoadError as e:
                print(str(e), file=sys.stderr)
                sys.exit(1)
            watchlist_set = set()

        app = HighLowTUI(provider=provider, watchlist_symbols=watchlist_set)

    app.run()


def _load_symbols(file: str = "tickers.json", watchlist: str = "") -> list[str]:
    """Load symbol list from a ticker file or named watchlist."""
    if watchlist:
        try:
            return load_watchlist(watchlist)
        except WatchlistLoadError as e:
            print(f"[HighlowTicker] {e}", file=sys.stderr)
            sys.exit(1)
    import json as _json
    tickers_path = _ROOT / "tickers" / file
    try:
        return _json.loads(tickers_path.read_text())["symbols"]
    except Exception:
        return ["SPY", "QQQ", "DIA", "AAPL", "MSFT", "NVDA", "TSLA", "AMZN"]


if __name__ == "__main__":
    main()
