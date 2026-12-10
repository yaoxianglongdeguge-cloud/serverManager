# 备份与告警（稳定性）

## 备份

- **时间**：每天 03:30（`sm-backup.timer`，Persistent=true，关机错过会在开机后补跑）
- **内容**：
  - `/etc/serverManager`（配置与 TLS 私钥，权限 600）
  - 记忆库一致性快照（SQLite backup API，不受 WAL 写入影响）
  - `/srv/agentbox/audit`（审计）、`inventory`（机器快照）、`AGENTS.md`、`MACHINE.md`
  - MySQL `servermanager` 库（mysqldump --single-transaction）
  - `deploy/` 部署脚本与 `docs/`
- **位置**：`/srv/backups/daily/sm-<时间>.tar.gz` + `mysql-<时间>.sql.gz`
- **保留**：7 天，自动清理
- **校验**：tar 可读、gzip 可解、SQL 含 CREATE TABLE；失败发邮件告警
- **日志**：`/var/log/sm-backup.log`

### 手动备份

```bash
sudo /srv/serverManager/deploy/sm-backup.sh
```

### 恢复示例

```bash
# 文件（配置/审计/记忆/机器档案）
mkdir -p /tmp/restore && tar xzf /srv/backups/daily/sm-<时间>.tar.gz -C /tmp/restore
# 记忆库（先停管家，避免写冲突）
sudo systemctl stop sm-butler sm-butler-full
sudo cp /tmp/restore/srv/agentbox/memory/memory.db /srv/agentbox/memory/memory.db
sudo chown agentbot:sm /srv/agentbox/memory/memory.db
sudo systemctl start sm-butler sm-butler-full

# MySQL
gunzip -c /srv/backups/daily/mysql-<时间>.sql.gz | \
  /home/mryao/opt/mysql/bin/mysql --socket=/tmp/mysql.sock -uroot
```

## 告警

- **发送器**：`deploy/sm-alert.py`（QQ 邮箱 SMTP_SSL，读 `/etc/serverManager/mail.env`，
  发给 `SM_MAIL_ADDR` 自己；无配置时只写日志）
- **触发**：
  1. `sm-healthcheck-watch.timer`（每 10 分钟）跑完整自检，FAIL>0 时告警（1 小时去重）；
  2. 根分区使用率 ≥ 90% 告警（1 小时去重）；
  3. 每日备份失败告警。
- **日志**：`/var/log/sm-alert.log`、`/var/log/sm-healthcheck-watch.log`

### 测试告警

```bash
sudo /usr/bin/python3 /srv/serverManager/deploy/sm-alert.py \
  --subject "告警链路测试" --body "收到即说明邮件告警可用"
```
