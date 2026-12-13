#!/bin/bash
# 健康巡检（root，每 10 分钟）：跑 healthcheck，失败则邮件告警（1 小时内去重）
set -uo pipefail

HC=/srv/serverManager/deploy/healthcheck.sh
ALERT=/srv/serverManager/deploy/sm-alert.py
LOG=/var/log/sm-healthcheck-watch.log

OUT=$(SM_HC_QUICK=1 bash "$HC" 2>&1) || true
FAIL=$(echo "$OUT" | sed -n 's/.*FAIL=\([0-9]\+\).*/\1/p' | tail -1)
FAIL=${FAIL:-0}

echo "$(date '+%F %T') FAIL=$FAIL" >> "$LOG"

if [ "$FAIL" -gt 0 ]; then
  BAD=$(echo "$OUT" | grep '❌' | head -10 | sed 's/\x1b\[[0-9;]*m//g')
  echo "$BAD" >> "$LOG" 
  /usr/bin/python3 "$ALERT" --subject "健康检查失败（$FAIL 项）" \
    --body "$BAD" --dedupe-key health --dedupe-sec 3600 >/dev/null 2>&1 || true
  exit 1
fi

# 磁盘水位
USE=$(df -P / | awk 'NR==2{gsub("%","",$5); print $5}')
if [ "${USE:-0}" -ge 90 ]; then
  /usr/bin/python3 "$ALERT" --subject "根分区使用率 ${USE}%" \
    --body "$(df -h /)" --dedupe-key disk --dedupe-sec 3600 >/dev/null 2>&1 || true
fi

# 每日预算软上限提醒（管家写 flag，这里发邮件并标记）
for f in /srv/agentbox/alert/daily-soft-*.flag; do
  [ -e "$f" ] || continue
  MSG=$(cat "$f")
  /usr/bin/python3 "$ALERT" --subject "每日 API 预算提醒" --body "$MSG" >/dev/null 2>&1 || true
  mv "$f" "$f.sent"
done
