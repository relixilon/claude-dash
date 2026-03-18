#!/usr/bin/env bash
# Background daemon: refreshes Claude polybar module every 60 seconds
while true; do
    sleep 60
    polybar-msg action "claude" hook 0
done
