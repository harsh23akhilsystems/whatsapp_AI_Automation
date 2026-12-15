#!/usr/bin/env bash
# Stop any running copy of THIS bot (port 8001) and its ngrok tunnel.
# Never touches port 8000 (the Smart Lab Report app).
pids=$(ss -ltnpH 'sport = :8001' 2>/dev/null | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u)
if [ -n "$pids" ]; then echo "Stopping bot on port 8001 (pid $pids)"; kill $pids 2>/dev/null; else echo "Bot not running"; fi
if pkill -f "(^|/)ngrok http 8001" 2>/dev/null; then echo "Stopped ngrok tunnel"; else echo "ngrok not running"; fi
sleep 1
exit 0
