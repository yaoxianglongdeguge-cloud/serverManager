# 健康检查 / 告警速查

用户问「健康检查为什么失败」「什么失败了」「有没有异常」时，**2~3 步内**给出结论，不要自己发明检查命令、不要跑长任务。

## 直接在日志里找答案（优先）

1. `read /var/log/sm-healthcheck-watch.log`（最近 20 行）：
   - `FAIL=N` 是失败项数量；失败项名称会紧跟在后面（含 ❌ 的行）。
2. `read /var/log/sm-alert.log`（最近 10 行）：
   - `SENT` = 已发告警邮件；`SKIP` = 去重跳过；`NO_MAIL_CONFIG` = 没配邮件。
3. 需要完整复跑时（只读，安全）：
   `sudo bash /srv/serverManager/deploy/healthcheck.sh`
   - 快速模式（跳过要花钱的端到端任务）：`SM_HC_QUICK=1 sudo bash /srv/serverManager/deploy/healthcheck.sh`

## 常见失败项对照

| 失败项 | 可能原因 | 处理 |
|---|---|---|
| git 仓库分支为 main | root 下 git 报 dubious ownership | 已用 `git -c safe.directory=...` 兼容；仍失败则 `git config --global --add safe.directory /srv/serverManager` |
| 任务闭环（提交→模型→返回） | 模型/代理暂时不可用或超时 | 看 `journalctl -u sm-butler -n 20`、`journalctl -u sm-proxy -n 20` |
| 48h 内有备份 | 备份失败/未跑 | 看 `/var/log/sm-backup.log`，手动跑 `sudo /srv/serverManager/deploy/sm-backup.sh` |
| 某服务运行中 | 服务挂了 | `systemctl status <服务>`，`journalctl -u <服务> -n 30` |
| 网络由 nftables 白名单限制 / nft 表存在 | 非 root 运行或 egress-sync 异常 | `sudo bash deploy/healthcheck.sh`；`systemctl status sm-egress-sync.timer` |

## 注意

- **禁止在任务里跑完整 healthcheck.sh**：它会提交端到端测试任务，和当前任务互相排队导致超时（已加 SM_FROM_AGENT 保护，但仍建议直接用日志）。


- 不要因为一个失败项就重启所有服务；先看日志定位。
- 不要提交长任务做全量排查；用户只问「什么失败了」时，读完上面两个日志即可回答。
