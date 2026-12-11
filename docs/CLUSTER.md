# 集群组网（Headscale + Tailscale）

## 架构
- 控制面：云 `39.96.200.248` 上的 Headscale v0.29.8，HTTPS：`https://headscale.mryao.me:8080`
- 域名：`mryao.me` 在阿里云 DNS；`headscale` A 记录 → 39.96.200.248
- 证书：Let's Encrypt（DNS-01，acme.sh），存于云 `/etc/headscale/tls/`
- 数据面：节点间 WireGuard（Tailscale），打洞失败自动走内嵌 DERP（region 999）

## 已入网节点
| 主机名 | Tailscale IP |
|---|---|
| debian-home | 100.64.0.1 |
| cloud-relay | 100.64.0.2 |

## 新节点入网（Debian/Ubuntu）
```bash
sudo bash /srv/serverManager/deploy/cluster-join.sh <预授权key> <主机名>
```
预授权 key 生成（云上）：
```bash
ssh root@39.96.200.248 'headscale preauthkeys create --user 1 --reusable --expiration 720h'
```

## 验证
- `tailscale status`：节点 online
- `tailscale ping <peer>`：direct 表示 P2P 打通，relay 表示走 DERP
- 控制面健康：`curl https://headscale.mryao.me:8080/health`

## 注意
- 证书续期需要阿里云 DNS 的 AccessKey（DNS-01），当前证书有效期约 90 天，到期前需补充新 key 并执行 acme.sh 续期。
- ufw 需放行 8080/tcp（控制面）与 3478/udp（DERP STUN）。
