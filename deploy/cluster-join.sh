#!/bin/bash
# Debian/Ubuntu 一键加入 serverManager 集群（Headscale）
# 用法: sudo bash cluster-join.sh <预授权key> [主机名]
set -u
KEY=${1:?用法: cluster-join.sh <预授权key> [主机名]}
HOST=${2:-$(hostname)}
URL=${SM_HEADSCALE_URL:-https://headscale.mryao.me:8080}
curl -fsSL https://tailscale.com/install.sh | sh >/dev/null 2>&1 || { echo "安装 tailscale 失败"; exit 1; }
tailscale up --login-server "$URL" --authkey "$KEY" --hostname "$HOST" --accept-dns=false --accept-routes=false
systemctl enable --now tailscaled >/dev/null 2>&1
sleep 2
tailscale status || true
tailscale ip -4 || true
