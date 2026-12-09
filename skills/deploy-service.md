# 部署服务

1. 前置检查：目标模式（标准=沙箱 / 完全=root）、磁盘 `df -h`、依赖服务状态。
2. 取代码/构建：在工作区 `/srv/agentbox/work` 下操作；需要下载走白名单网络。
3. 安装到系统目录（完全模式）：
   - 先备份原文件（`cp x x.bak.$(date +%s)`）
   - 写入新文件/配置
   - `systemctl daemon-reload`（如改 unit）
   - `systemctl restart <unit>`
4. 验证（必须）：
   - `systemctl is-active <unit>`
   - `journalctl -u <unit> -n 20 --no-pager` 看启动是否干净
   - 健康检查命令（curl 本地端口 / 业务自检）
5. 回滚预案：保留备份路径，命令写进最终答复。
6. 输出：部署了什么 → 验证证据 → 回滚命令。
