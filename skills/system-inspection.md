# 系统巡检

优先用 `probe` 工具采集（结构化、全面、可存档），而不是零散 shell：

1. `probe(area="inventory")` —— 全量快照 + 与上次的变化（变化检测）
2. `probe(area="system")` —— OS/内核/CPU/内存/负载
3. `probe(area="hardware")` —— CPU/主板/BIOS/PCI/USB/GPU/温度/SMART
4. `probe(area="network")` —— 网卡/链路/地址/路由/DNS/监听端口/连接
5. `probe(area="storage")` —— 挂载/容量/inode/IO/RAID/LVM
6. `probe(area="service")` + `probe(area="logs")` —— 运行/失败服务与错误日志
7. `probe(area="security")` —— 监听面/失败登录/sudo/防火墙/证书

输出：一张「项目 / 状态 / 证据」表；异常项给原因假设与下一步命令；最后给变化项（相比上次快照）。
