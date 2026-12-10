#!/bin/bash
# serverManager 每日备份（root 运行）
# 备份内容：配置(/etc/serverManager)、agent 数据(审计/记忆/机器档案/清单)、
#           MySQL servermanager 库、部署脚本与文档。
# 保留 7 天；失败发邮件告警。
set -uo pipefail

BACKUP_DIR=${SM_BACKUP_DIR:-/srv/backups/daily}
LOG=/var/log/sm-backup.log
TS=$(date +%Y%m%d-%H%M%S)
ALERT="/srv/serverManager/deploy/sm-alert.py"
MYSQLDUMP=/home/mryao/opt/mysql/bin/mysqldump
MYSQL_SOCK=/tmp/mysql.sock
DB=servermanager

mkdir -p "$BACKUP_DIR"
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
fail() {
  log "FAIL $*"
  [ -x "$ALERT" ] && /usr/bin/python3 "$ALERT" \
    --subject "每日备份失败" --body "备份失败：$*" >/dev/null 2>&1 || true
  exit 1
}

log "=== 备份开始 $TS ==="

# 0) 磁盘空间检查（至少 2GB）
AVAIL_KB=$(df -Pk /srv | awk 'NR==2{print $4}')
[ "${AVAIL_KB:-0}" -gt 2097152 ] || fail "磁盘可用空间不足（${AVAIL_KB}KB）"

# 1) 记忆库一致性快照（避免 WAL 写入中途）
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
/usr/bin/python3 - "$STAGE" <<'PY' || fail "记忆库快照失败"
import sqlite3, sys
stage = sys.argv[1]
src = sqlite3.connect("/srv/agentbox/memory/memory.db", timeout=10)
dst = sqlite3.connect(stage + "/memory.db")
src.backup(dst)
dst.close(); src.close()
PY

# 2) 文件备份
TAR="$BACKUP_DIR/sm-$TS.tar.gz"
tar czf "$TAR" --warning=no-file-changed \
  /etc/serverManager \
  "$STAGE/memory.db" \
  /srv/agentbox/audit \
  /srv/agentbox/inventory \
  /srv/agentbox/AGENTS.md \
  /srv/agentbox/MACHINE.md \
  /srv/serverManager/deploy \
  /srv/serverManager/docs 2>/dev/null
[ -s "$TAR" ] || fail "文件备份为空"
tar tzf "$TAR" >/dev/null 2>&1 || fail "文件备份损坏（tar 校验失败）"
chmod 600 "$TAR"

# 3) MySQL 备份
SQL="$BACKUP_DIR/mysql-$TS.sql.gz"
"$MYSQLDUMP" --socket="$MYSQL_SOCK" -uroot --single-transaction --routines --events \
  --databases "$DB" 2>/dev/null | gzip > "$SQL"
[ -s "$SQL" ] || fail "MySQL 备份为空"
gzip -t "$SQL" 2>/dev/null || fail "MySQL 备份损坏（gzip 校验失败）"
TABLE_N=$(gunzip -c "$SQL" | grep -c "CREATE TABLE" || true)
[ "${TABLE_N:-0}" -gt 0 ] || fail "MySQL 备份内容异常（无 CREATE TABLE）"
chmod 600 "$SQL"

# 4) 清理 7 天前
find "$BACKUP_DIR" -name 'sm-*.tar.gz' -mtime +7 -delete 2>/dev/null
find "$BACKUP_DIR" -name 'mysql-*.sql.gz' -mtime +7 -delete 2>/dev/null

SIZE_TAR=$(du -h "$TAR" | cut -f1)
SIZE_SQL=$(du -h "$SQL" | cut -f1)
COUNT=$(ls -1 "$BACKUP_DIR" | wc -l)
log "OK tar=$TAR ($SIZE_TAR) sql=$SQL ($SIZE_SQL) 目录文件数=$COUNT"
echo "备份完成：$TAR ($SIZE_TAR)，$SQL ($SIZE_SQL)"
