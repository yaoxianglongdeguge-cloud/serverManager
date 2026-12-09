# 系统巡检

按固定顺序检查，发现异常项再深入；最后输出一张「项目 / 状态 / 说明」表格。

1. 基础：`uptime`、`nproc`、`free -m`、`df -h`（关注根分区与 inode：`df -i`）
2. 进程：`ps aux --sort=-%cpu | head`、`ps aux --sort=-%mem | head`
3. 网络：`ss -s`、`ss -lntup | head -30`、`ip -br addr`
4. 服务：`systemctl list-units --type=service --state=failed`、`systemctl --failed`
5. 日志：`journalctl -p err --since "24 hours ago" --no-pager | tail -30`
6. 安全：`last -n 10`、`ss -lntup | grep -v 127.0.0.1`（找出监听公网的服务）
7. 汇总：正常项一句话带过，异常项给出原因假设与下一步命令。
