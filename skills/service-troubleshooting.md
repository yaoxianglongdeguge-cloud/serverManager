# 服务排障

目标：定位某个 systemd 服务为什么异常/退出了。

1. 状态：`systemctl status <unit> --no-pager -l`
2. 日志：`journalctl -u <unit> -n 100 --no-pager`；再按时间过滤
   `journalctl -u <unit> --since "1 hour ago" --no-pager`
3. 失败原因分类：
   - 配置错误 → 检查 `systemctl cat <unit>` 与 `/etc` 下配置
   - 端口占用 → `ss -lntp | grep <port>`
   - 权限/路径 → 看错误里 Permission denied / No such file
   - 依赖服务 → `systemctl list-dependencies <unit>`
   - 资源 → `dmesg | tail`、`free -m`
4. 复现验证：`systemctl restart` 前先确认（标准模式只能只读，需用户/完全模式授权）。
5. 输出：现象 → 根因 → 证据（日志片段）→ 修复建议（可直接执行的命令）。
