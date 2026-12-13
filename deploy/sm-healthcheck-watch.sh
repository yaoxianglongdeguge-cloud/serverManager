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

STATE=/run/sm-hc-fail.state
if [ "$FAIL" -gt 0 ]; then
  BAD=$(echo "$OUT" | grep '❌' | head -10 | sed 's/\x1b\[[0-9;]*m//g')
  echo "$BAD" >> "$LOG"
  NOW=$(date +%s); PREV=0; PREV_TS=0
  [ -f "$STATE" ] && read -r PREV PREV_TS < "$STATE" 2>/dev/null || true
  if [ "${PREV:-0}" -gt 0 ] && [ $((NOW - ${PREV_TS:-0})) -lt 1800 ]; then
    CONSEC=$((PREV + 1))
  else
    CONSEC=1
  fi
  echo "$CONSEC $NOW" > "$STATE"
  if [ "$CONSEC" -lt 2 ]; then
    echo "$(date '+%F %T') FAIL=$FAIL 连续第 $CONSEC 次，暂不告警（防抖）" >> "$LOG"
    exit 1
  fi 
  /usr/bin/python3 "$ALERT" --subject "健康检查失败（$FAIL 项，连续 $CONSEC 次）" \
    --body "$BAD" --dedupe-key health --dedupe-sec 3600 >/dev/null 2>&1 || true
  exit 1
fi

rm -f "$STATE"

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
