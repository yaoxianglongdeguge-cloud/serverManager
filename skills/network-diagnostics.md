# 网络诊断

1. `probe(area="network")` 先拿全貌：网卡状态/速率/双工/错误计数、IP、路由、DNS、监听端口、连接。
2. 分层定位：
   - 物理层：链路 up？速率/双工是否降级？`ethtool <nic>`；WiFi 看 SSID/信号/速率。
   - 地址层：IPv4/IPv6 地址、默认路由、邻居表（`ip neigh`）。
   - DNS：`resolvectl status` / `/etc/resolv.conf`；`getent hosts <域名>`。
   - 端口/服务：`ss -tulpn`、`probe(area="service")`。
   - 防火墙：`probe(area="security")`。
   - 延迟/丢包：只读探测用 `ping -c 5`、`ip -s link` 的错误计数。
3. 输出：哪一层有问题 → 证据（计数/状态）→ 修复建议（命令），不要直接改网络配置。
