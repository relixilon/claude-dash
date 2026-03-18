# claude-dash

Claude Code usage dashboard and Polybar widget for Archcraft/Linux.

## Features

- **Terminal dashboard** — token usage, costs, and rate limits in a rich TUI
- **Polybar widget** — live Claude Code token usage in your status bar, click to toggle between token count and percentage

Both read directly from `~/.claude/` local logs — no API key required for the Polybar widget.

## Requirements

```bash
pip install rich requests
```

## Polybar widget

Shows today's Claude Code token usage in your bar. Click to toggle between `󱙺 31K` and `󱙺 6%`.

### Setup

1. Add to your polybar modules file:

```ini
[module/claude]
type = custom/ipc
hook-0 = python3 /path/to/polybar-tokens.py
initial = 1
click-left = /path/to/polybar-toggle.sh
```

2. Add `claude` to your `modules-right` in your polybar config.

3. Start the refresh daemon (add to your bar launch script):

```bash
/path/to/polybar-refresh.sh &
```

4. Adjust `DAILY_LIMIT` in `polybar-tokens.py` to set your own daily token budget (default: 500,000).

## Terminal dashboard

```bash
python3 dashboard.py
```

Set these env vars for full functionality:
- `ANTHROPIC_API_KEY` — rate limit info
- `ANTHROPIC_ADMIN_API_KEY` — historical usage and cost data
