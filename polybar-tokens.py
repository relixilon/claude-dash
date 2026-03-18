#!/usr/bin/env python3
"""Polybar module: Claude Code daily token usage from local ~/.claude logs.
Toggles between token count and percentage of daily limit on click.
"""

import json
import glob
import os
from datetime import datetime, timezone

PROJECTS_DIR = os.path.expanduser("~/.claude/projects")
MODE_FILE    = os.path.expanduser("~/.cache/claude-polybar-mode")
DAILY_LIMIT  = 500_000  # adjust to your typical daily max

COLOR_GOOD  = "%{F#5fd7af}"
COLOR_WARN  = "%{F#f7c948}"
COLOR_BAD   = "%{F#e05c65}"
COLOR_RESET = "%{F-}"

def fmt_tokens(n):
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n/1_000:.0f}K"
    return str(n)

def get_mode():
    try:
        return open(MODE_FILE).read().strip()
    except Exception:
        return "tokens"

def get_today_tokens():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    total = 0
    for path in glob.glob(f"{PROJECTS_DIR}/**/*.jsonl", recursive=True):
        try:
            with open(path) as f:
                for line in f:
                    try:
                        d = json.loads(line)
                        if not d.get("timestamp", "").startswith(today):
                            continue
                        usage = d.get("message", {}).get("usage", {})
                        if usage:
                            total += usage.get("input_tokens", 0)
                            total += usage.get("output_tokens", 0)
                    except Exception:
                        pass
        except Exception:
            pass
    return total

def color_for(pct):
    if pct < 50:
        return COLOR_GOOD
    elif pct < 80:
        return COLOR_WARN
    else:
        return COLOR_BAD

def main():
    total = get_today_tokens()
    pct   = min(100, total / DAILY_LIMIT * 100)
    color = color_for(pct)
    mode  = get_mode()

    if mode == "percent":
        label = f"{pct:.0f}%"
    else:
        label = fmt_tokens(total) if total > 0 else "0"

    print(f"{color}󱙺 {label}{COLOR_RESET}")

if __name__ == "__main__":
    main()
