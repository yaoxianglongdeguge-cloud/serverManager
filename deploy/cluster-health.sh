#!/bin/bash
# 集群健康检查：tailscale 是否在线、P2P/中继状态、对端连通性
set -u
LOG=/var/log/sm-cluster-health.log
ts=$(tailscale status 2>/dev/null | head -5)
online=$(echo "$ts" | grep -c 'linux' || true)
[ "$online" -gt 0 ] || { tailscale up --login-server http://39.96.200.248:8080 >/dev/null 2>&1; }
echo "$(date '+%F %T') nodes=$online" >> "$LOG"
tail -n 2000 "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
