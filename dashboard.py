#!/usr/bin/env python3
"""Claude API Usage Dashboard - Terminal TUI"""

import os
import sys
import time
import json
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.progress import BarColumn, Progress, TextColumn
from rich.columns import Columns
from rich import box
from rich.align import Align
from rich.rule import Rule

# ─── Config ───────────────────────────────────────────────────────────────────
API_KEY       = os.environ.get("ANTHROPIC_API_KEY", "")
ADMIN_KEY     = os.environ.get("ANTHROPIC_ADMIN_API_KEY", "")
BASE_URL      = "https://api.anthropic.com"
API_VERSION   = "2023-06-01"
REFRESH_SECS  = 60
CACHE_FILE    = os.path.expanduser("~/.cache/claude-tokens.json")

console = Console()

# Token pricing per million tokens (USD)
PRICING = {
    "claude-opus-4-6":      {"input": 15.0,   "output": 75.0,  "cache_read": 1.5},
    "claude-sonnet-4-6":    {"input": 3.0,    "output": 15.0,  "cache_read": 0.3},
    "claude-haiku-4-5":     {"input": 0.8,    "output": 4.0,   "cache_read": 0.08},
    "claude-opus-4-5":      {"input": 15.0,   "output": 75.0,  "cache_read": 1.5},
    "claude-sonnet-4-5":    {"input": 3.0,    "output": 15.0,  "cache_read": 0.3},
    "claude-haiku-4-5-20251001": {"input": 0.8, "output": 4.0, "cache_read": 0.08},
}

# ─── State (updated by background thread) ────────────────────────────────────
state = {
    "rate_limits": {},
    "usage_today": {},
    "usage_7d": [],
    "cost_7d": [],
    "by_model": {},
    "last_updated": None,
    "error": None,
    "loading": True,
}
state_lock = threading.Lock()

# ─── API helpers ──────────────────────────────────────────────────────────────
def admin_headers():
    return {"x-api-key": ADMIN_KEY, "anthropic-version": API_VERSION}

def api_headers():
    return {"x-api-key": API_KEY, "anthropic-version": API_VERSION,
            "content-type": "application/json"}

def get_rate_limits() -> dict:
    """Make a minimal API call to grab rate-limit headers."""
    if not API_KEY:
        return {}
    try:
        resp = requests.post(
            f"{BASE_URL}/v1/messages",
            headers=api_headers(),
            json={"model": "claude-haiku-4-5-20251001",
                  "max_tokens": 1,
                  "messages": [{"role": "user", "content": "hi"}]},
            timeout=10,
        )
        h = resp.headers
        result = {}
        for key in [
            "anthropic-ratelimit-requests-limit",
            "anthropic-ratelimit-requests-remaining",
            "anthropic-ratelimit-requests-reset",
            "anthropic-ratelimit-input-tokens-limit",
            "anthropic-ratelimit-input-tokens-remaining",
            "anthropic-ratelimit-input-tokens-reset",
            "anthropic-ratelimit-output-tokens-limit",
            "anthropic-ratelimit-output-tokens-remaining",
            "anthropic-ratelimit-output-tokens-reset",
            "anthropic-ratelimit-tokens-limit",
            "anthropic-ratelimit-tokens-remaining",
        ]:
            if key in h:
                result[key] = h[key]
        return result
    except Exception as e:
        return {"error": str(e)}

def get_usage(days: int = 7) -> list:
    """Fetch usage from Admin API."""
    if not ADMIN_KEY:
        return []
    try:
        now = datetime.now(timezone.utc)
        start = (now - timedelta(days=days)).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        end = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        resp = requests.get(
            f"{BASE_URL}/v1/organizations/usage_report/messages",
            headers=admin_headers(),
            params={"starting_at": start, "ending_at": end,
                    "bucket_width": "1d", "group_by[]": "model"},
            timeout=15,
        )
        if resp.status_code == 200:
            return resp.json().get("data", [])
        return []
    except Exception:
        return []

def parse_usage(raw: list) -> tuple[dict, list, dict]:
    """Return (today_totals, daily_list, by_model)."""
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today = {"input": 0, "output": 0, "cache_read": 0, "cache_create": 0}
    daily = []
    by_model: dict[str, dict] = {}

    for bucket in raw:
        day = bucket.get("starting_at", "")[:10]
        day_totals = {"date": day, "input": 0, "output": 0, "cache_read": 0}
        for r in bucket.get("results", []):
            model = r.get("model", "unknown")
            inp   = r.get("uncached_input_tokens", 0)
            out   = r.get("output_tokens", 0)
            cr    = r.get("cache_read_input_tokens", 0)
            cc_data = r.get("cache_creation", {})
            cc    = sum(cc_data.values()) if isinstance(cc_data, dict) else 0

            day_totals["input"]      += inp
            day_totals["output"]     += out
            day_totals["cache_read"] += cr

            if model not in by_model:
                by_model[model] = {"input": 0, "output": 0, "cache_read": 0}
            by_model[model]["input"]      += inp
            by_model[model]["output"]     += out
            by_model[model]["cache_read"] += cr

            if day == today_str:
                today["input"]       += inp
                today["output"]      += out
                today["cache_read"]  += cr
                today["cache_create"] += cc

        daily.append(day_totals)

    daily.sort(key=lambda x: x["date"])
    return today, daily, by_model

def calc_cost(inp, out, cr, model) -> float:
    p = PRICING.get(model) or PRICING.get("claude-sonnet-4-6")
    return (inp * p["input"] + out * p["output"] + cr * p["cache_read"]) / 1_000_000

def fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n/1_000:.0f}K"
    return str(n)

def fmt_cost(usd: float) -> str:
    return f"${usd:.4f}"

# ─── Background refresh ───────────────────────────────────────────────────────
def refresh_data():
    while True:
        try:
            rl   = get_rate_limits()
            raw  = get_usage(7)
            today, daily, by_model = parse_usage(raw)
            with state_lock:
                state["rate_limits"]  = rl
                state["usage_today"]  = today
                state["usage_7d"]     = daily
                state["by_model"]     = by_model
                state["last_updated"] = datetime.now()
                state["loading"]      = False
                state["error"]        = None
                # Write cache for polybar
                write_cache(rl)
        except Exception as e:
            with state_lock:
                state["error"]   = str(e)
                state["loading"] = False
        time.sleep(REFRESH_SECS)

def write_cache(rl: dict):
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        data = {
            "timestamp": time.time(),
            "rate_limits": rl,
        }
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f)
    except Exception:
        pass

# ─── Render functions ─────────────────────────────────────────────────────────
def make_header() -> Text:
    t = Text(justify="center")
    t.append("󱙺  Claude API Dashboard", style="bold cyan")
    with state_lock:
        lu = state["last_updated"]
        loading = state["loading"]
    if loading:
        t.append("   [yellow]Loading...[/yellow]")
    elif lu:
        t.append(f"   updated {lu.strftime('%H:%M:%S')}", style="dim")
    t.append("   [dim]q/Ctrl+C: quit[/dim]")
    return t

def pct_bar(pct: float, width: int = 20) -> Text:
    filled = int(pct / 100 * width)
    bar = "█" * filled + "░" * (width - filled)
    if pct > 75:
        color = "green"
    elif pct > 40:
        color = "yellow"
    else:
        color = "red"
    t = Text()
    t.append(bar[:filled], style=color)
    t.append(bar[filled:], style="dim")
    t.append(f"  {pct:.0f}%", style=color + " bold")
    return t

def make_rate_limits_panel() -> Panel:
    with state_lock:
        rl = state["rate_limits"].copy()
        err = state.get("error")

    if not API_KEY:
        return Panel("[yellow]Set ANTHROPIC_API_KEY to see rate limits[/yellow]",
                     title="[bold]⚡ Rate Limits[/bold]", border_style="yellow")

    t = Table.grid(padding=(0, 1))
    t.add_column(style="dim", width=20)
    t.add_column()

    def get_pct(remaining_key, limit_key):
        try:
            rem = int(rl.get(remaining_key, 0))
            lim = int(rl.get(limit_key, 1))
            return (rem / lim * 100) if lim else 0, rem, lim
        except Exception:
            return 0, 0, 0

    # Requests
    req_pct, req_rem, req_lim = get_pct(
        "anthropic-ratelimit-requests-remaining",
        "anthropic-ratelimit-requests-limit")
    t.add_row("Requests", pct_bar(req_pct))
    t.add_row("", Text(f"{req_rem:,} / {req_lim:,} remaining", style="dim"))

    t.add_row("", "")

    # Input tokens
    in_pct, in_rem, in_lim = get_pct(
        "anthropic-ratelimit-input-tokens-remaining",
        "anthropic-ratelimit-input-tokens-limit")
    t.add_row("Input tokens", pct_bar(in_pct))
    t.add_row("", Text(f"{fmt_tokens(in_rem)} / {fmt_tokens(in_lim)} remaining", style="dim"))

    t.add_row("", "")

    # Output tokens
    out_pct, out_rem, out_lim = get_pct(
        "anthropic-ratelimit-output-tokens-remaining",
        "anthropic-ratelimit-output-tokens-limit")
    t.add_row("Output tokens", pct_bar(out_pct))
    t.add_row("", Text(f"{fmt_tokens(out_rem)} / {fmt_tokens(out_lim)} remaining", style="dim"))

    # Reset time
    reset = rl.get("anthropic-ratelimit-input-tokens-reset", "")
    if reset:
        try:
            reset_dt = datetime.fromisoformat(reset.replace("Z", "+00:00"))
            delta = reset_dt - datetime.now(timezone.utc)
            secs = max(0, int(delta.total_seconds()))
            t.add_row("", "")
            t.add_row("Resets in", Text(f"{secs}s", style="cyan"))
        except Exception:
            pass

    if not rl or "error" in rl:
        return Panel(
            Text("Could not fetch rate limits\n" + rl.get("error", ""), style="red"),
            title="[bold]⚡ Rate Limits[/bold]", border_style="red")

    return Panel(t, title="[bold cyan]⚡ Rate Limits[/bold cyan]", border_style="cyan")

def make_today_panel() -> Panel:
    with state_lock:
        today = state["usage_today"].copy()
        admin = bool(ADMIN_KEY)

    if not admin:
        return Panel(
            "[yellow]Set ANTHROPIC_ADMIN_API_KEY to see usage history[/yellow]",
            title="[bold]📊 Today's Usage[/bold]", border_style="yellow")

    t = Table.grid(padding=(0, 1))
    t.add_column(style="dim", width=16)
    t.add_column(style="bold")

    inp = today.get("input", 0)
    out = today.get("output", 0)
    cr  = today.get("cache_read", 0)
    cc  = today.get("cache_create", 0)
    total = inp + out + cr

    t.add_row("Input tokens",  Text(fmt_tokens(inp),  style="green"))
    t.add_row("Output tokens", Text(fmt_tokens(out),  style="blue"))
    t.add_row("Cache reads",   Text(fmt_tokens(cr),   style="cyan"))
    t.add_row("Cache creates", Text(fmt_tokens(cc),   style="yellow"))
    t.add_row("", "")
    t.add_row("Total tokens",  Text(fmt_tokens(total), style="bold white"))

    # Rough cost estimate (average pricing)
    cost_est = (inp * 3.0 + out * 15.0 + cr * 0.3) / 1_000_000
    t.add_row("Est. cost",     Text(fmt_cost(cost_est), style="bold magenta"))

    return Panel(t, title="[bold green]📊 Today's Usage[/bold green]", border_style="green")

def make_history_panel() -> Panel:
    with state_lock:
        daily = state["usage_7d"][:]
        admin = bool(ADMIN_KEY)

    if not admin:
        return Panel("[yellow]Set ANTHROPIC_ADMIN_API_KEY[/yellow]",
                     title="[bold]📅 Last 7 Days[/bold]", border_style="yellow")

    t = Table(box=box.SIMPLE, padding=(0, 1), show_header=False)
    t.add_column("Date",   style="dim",  width=10)
    t.add_column("Bar",    width=28)
    t.add_column("Tokens", style="bold", width=8)
    t.add_column("Cost",   style="magenta", width=9)

    if not daily:
        t.add_row("—", Text("No data"), "", "")
        return Panel(t, title="[bold blue]📅 Last 7 Days[/bold blue]", border_style="blue")

    max_tokens = max((d["input"] + d["output"] + d["cache_read"]) for d in daily) or 1

    for d in daily[-7:]:
        total = d["input"] + d["output"] + d["cache_read"]
        pct   = total / max_tokens * 100
        cost  = (d["input"] * 3.0 + d["output"] * 15.0 + d["cache_read"] * 0.3) / 1_000_000

        bar_w = 26
        filled = int(pct / 100 * bar_w)
        bar_txt = Text()
        bar_txt.append("█" * filled, style="blue")
        bar_txt.append("░" * (bar_w - filled), style="dim")

        t.add_row(d["date"][5:], bar_txt, fmt_tokens(total), fmt_cost(cost))

    return Panel(t, title="[bold blue]📅 Last 7 Days[/bold blue]", border_style="blue")

def make_models_panel() -> Panel:
    with state_lock:
        by_model = state["by_model"].copy()
        admin = bool(ADMIN_KEY)

    if not admin:
        return Panel("[yellow]Set ANTHROPIC_ADMIN_API_KEY[/yellow]",
                     title="[bold]🤖 By Model[/bold]", border_style="yellow")

    t = Table(box=box.SIMPLE, padding=(0, 1), show_header=False)
    t.add_column("Model",  style="dim",     width=24)
    t.add_column("Bar",    width=22)
    t.add_column("Tokens", style="bold",    width=7)
    t.add_column("Cost",   style="magenta", width=9)

    if not by_model:
        t.add_row("—", Text("No data"), "", "")
        return Panel(t, title="[bold yellow]🤖 By Model[/bold yellow]", border_style="yellow")

    totals = {m: v["input"] + v["output"] + v["cache_read"] for m, v in by_model.items()}
    max_t  = max(totals.values()) or 1

    COLORS = ["cyan", "green", "magenta", "blue", "yellow"]
    for i, (model, val) in enumerate(sorted(totals.items(), key=lambda x: -x[1])):
        v     = by_model[model]
        total = totals[model]
        pct   = total / max_t * 100
        cost  = (v["input"] * 3.0 + v["output"] * 15.0 + v["cache_read"] * 0.3) / 1_000_000
        color = COLORS[i % len(COLORS)]

        bar_w  = 20
        filled = int(pct / 100 * bar_w)
        bar_txt = Text()
        bar_txt.append("█" * filled, style=color)
        bar_txt.append("░" * (bar_w - filled), style="dim")

        short_name = model.replace("claude-", "").replace("-20251001", "")
        t.add_row(short_name, bar_txt, fmt_tokens(total), fmt_cost(cost))

    return Panel(t, title="[bold yellow]🤖 By Model[/bold yellow]", border_style="yellow")

# ─── Layout assembly ──────────────────────────────────────────────────────────
def make_layout() -> Layout:
    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="top",    size=14),
        Layout(name="bottom", size=18),
    )
    layout["top"].split_row(
        Layout(name="rate_limits"),
        Layout(name="today"),
    )
    layout["bottom"].split_row(
        Layout(name="history"),
        Layout(name="models"),
    )
    return layout

def render(layout: Layout):
    layout["header"].update(
        Panel(make_header(), style="bold", border_style="dim")
    )
    layout["rate_limits"].update(make_rate_limits_panel())
    layout["today"].update(make_today_panel())
    layout["history"].update(make_history_panel())
    layout["models"].update(make_models_panel())

# ─── Main ─────────────────────────────────────────────────────────────────────
def main():
    if not API_KEY and not ADMIN_KEY:
        console.print("[red]Error:[/red] Set ANTHROPIC_API_KEY and/or ANTHROPIC_ADMIN_API_KEY")
        console.print("  export ANTHROPIC_API_KEY=sk-ant-...")
        console.print("  export ANTHROPIC_ADMIN_API_KEY=sk-ant-admin-...")
        sys.exit(1)

    t = threading.Thread(target=refresh_data, daemon=True)
    t.start()

    layout = make_layout()

    try:
        with Live(layout, console=console, refresh_per_second=1, screen=True):
            while True:
                render(layout)
                time.sleep(1)
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    main()
