#!/usr/bin/env bash
# Toggle Claude polybar display between tokens and percent then refresh
MODE_FILE="$HOME/.cache/claude-polybar-mode"
current=$(cat "$MODE_FILE" 2>/dev/null || echo "tokens")
if [ "$current" = "tokens" ]; then
    echo "percent" > "$MODE_FILE"
else
    echo "tokens" > "$MODE_FILE"
fi
polybar-msg action "claude" hook 0
