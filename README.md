# serverManager —— Debian 集群管家（P1）

一个常驻在 Debian 上的 **AI 管家（butler）**：接收任务、用 DeepSeek 规划、在沙箱里调用工具执行、把结果回传。
以后扩展为"管家 + 多台工人（worker）"的集群模式，云服务器只做公网通信口。

## 架构（P1）

```
调用方 (mryao)
   │ 写入任务 JSON
   ▼
/srv/agentbox/inbox ──轮询──▶ butler (agentbot, systemd 沙箱)
                                 │  models: DeepSeek (经 8787 代理，key 不在本进程)
                                 │  外网:   出口代理 8788（白名单任意方法 / 白名单外只读）
                                 ▼
                          工具: shell / read_file / write_file / list_dir / http_fetch
                                 │
                                 ▼
/srv/agentbox/outbox  ◀──结果 / 审计 JSONL
```

## 目录

```
serverManager/
├── agent/
│   ├── butler.py        # 管家：任务轮询 + DeepSeek 工具循环 + 审计
│   ├── proxy.py         # 本地代理：8787 LLM 注入 key；8788 出口策略
│   └── sm_task.py       # 命令行提交任务并等待结果
├── deploy/
│   ├── install.sh       # 一键安装（root）
│   ├── sm-proxy.service # 代理 systemd 单元
│   └── sm-butler.service# 管家 systemd 单元（沙箱 + 网络白名单）
└── README.md
```

## 权限 / 网络模型

| 边界 | 规则 | 强制手段 |
|---|---|---|
| 文件 | 只能读写 `/srv/agentbox`；`/srv/serverManager` 只读；`/home/mryao` 不可见 | systemd `ProtectHome=yes`、`ProtectSystem=strict`、`ReadWritePaths=/srv/agentbox` |
| 权限 | 无 sudo、无 capabilities、不能改自身代码/服务 | 独立用户 `agentbot` + `CapabilityBoundingSet=` + `NoNewPrivileges=yes` |
| 网络（管家进程） | **只能访问 127.0.0.1**，没有 DNS、没有外网直连 | `IPAddressAllow=127.0.0.1 ::1` |
| 网络（shell 子进程） | 同样无外网（同一 cgroup） | 同上 |
| 外网工具 | 通过出口代理 `http_fetch`：白名单域名任意方法；其它只允许 `GET/HEAD`（只读），写方法 403 | `proxy.py` 策略 + `ALLOW_ANY_HOSTS` |
| API Key | 只在 `smproxy` 进程环境里（`/etc/serverManager/proxy.env`，600 root），管家进程看不到 | 本地 LLM 代理注入 `Authorization` |
| 审计 | 每次模型调用、工具调用、任务起止写 JSONL | `/srv/agentbox/audit/<task-id>.jsonl` |

**白名单**：`ALLOW_ANY_HOSTS`（当前仅 `api.deepseek.com`；以后把云 hub 域名加进去）。

## 记忆层（SQLite）

数据库：`/srv/agentbox/memory/memory.db`

| 表 | 内容 |
|---|---|
| `facts` | 长期事实：`key` 唯一、`value`、`tag`、`source`、`trust`（1=可信 / 0=外部不可信）、时间 |
| `tasks` | 任务历史：任务、状态、结果摘要、步数、耗时 |

- 每次任务结束自动写入一条 `tasks` 记录；
- 每次任务开始自动注入「最近 3 条任务摘要 + 命中的可信事实」（上限约 1800 字符，避免撑爆上下文）；
- 工具：`remember(key, value, tag, trusted)`、`recall(query, limit)`、`forget(key)`；
- 安全：只注入 `trust=1` 的事实；网页等外部内容用 `trusted=false` 存，不会自动注入，也不能冒充可信事实；
- **不存**密码、API Key、Token、私钥。

验证示例：

```bash
python3 /srv/serverManager/agent/sm_task.py "记住：集群节点 A 是 10.66.66.2，角色是管家，系统 Debian 13，标签 cluster"
python3 /srv/serverManager/agent/sm_task.py "集群里有哪些节点？"          # 应能答出 A
python3 /srv/serverManager/agent/sm_task.py "我上一条任务是什么？"        # 应能说出上一条任务
```

自检脚本的 `[7] 记忆层` 会做一次 remember/recall/forget 回路测试。

## 邮件通道（QQ 邮箱）

网关 `sm-mailgw.service`（用户 `smgw`）把邮箱变成远程任务通道：

```
你发邮件（主题 [SM] 任务内容） ──IMAP──▶ smgw 网关 ──写任务──▶ 管家
       你 ◀──SMTP 回信(Re:)──                     ◀──读结果──┘
```

- 邮箱：`2162582869@qq.com`（IMAP `imap.qq.com:993` / SMTP `smtp.qq.com:465`）
- **指令格式**：主题以 `[SM]` 开头，`[SM]` 之后是任务；正文可补充细节（引用行 `>` 之后会被忽略）
  例如：`[SM] 查看系统资源并总结`、`[SM] 记住：节点 B 是 10.66.66.3，角色计算节点`
- 只接受白名单发件人（`SM_MAIL_ALLOWED`，默认只有自己）；忽略 `Re:` 开头和带 `X-SM-Gateway` 头的邮件（防回环）
- 执行完回信：`Re: [SM] ...`，正文含状态/耗时/结果
- 授权码存 `/etc/serverManager/mail.env`（600 root），管家进程看不到；已处理 Message-ID 存 `/var/lib/smgw/state.json`，重启不重复执行

查看/排障：

```bash
systemctl status sm-mailgw
sudo journalctl -u sm-mailgw -f
cat /var/lib/smgw/state.json
```

## 安装

```bash
# 以 root 运行（会把 /home/mryao/serverManager 移动到 /srv/serverManager）
sudo bash ~/install.sh
```

安装内容：创建 `agentbot` / `smproxy` 用户和 `sm` 组（mryao 加入）、建目录、venv 装 `openai`、
把 API Key 落到 `/etc/serverManager/proxy.env`(600)、安装并启动 `sm-proxy` / `sm-butler` 两个服务。

## 使用

```bash
# 提交任务（等结果）
python3 /srv/serverManager/agent/sm_task.py "查看系统资源占用，并用中文总结"

# 自定义超时
python3 /srv/serverManager/agent/sm_task.py "写一个 bash 脚本统计日志里的错误数" --timeout=600
```

## 服务管理

```bash
systemctl status sm-proxy sm-butler
journalctl -u sm-butler -f          # 管家实时日志
journalctl -u sm-proxy -f           # 代理日志（含 egress 放行/拒绝记录）
ls /srv/agentbox/audit/             # 审计文件
```

## GitHub 同步（Debian 不持有 GitHub 凭据）

安全策略：**Debian 上不保存任何能写你 GitHub 的凭据**。Debian 只做本地 git 仓库，
由 Windows 作为“中转”：从 Debian 拉取 → 推送到 GitHub。

Windows 端仓库位置：`C:\Users\mryao\Documents\serverManager`
（`origin` = GitHub，`debian` = `ssh://mryao@10.66.66.2/srv/serverManager`）

```powershell
# 一键同步：Debian -> Windows -> GitHub
powershell -ExecutionPolicy Bypass -File C:\Users\mryao\Documents\serverManager\deploy\sync-to-github.ps1
```

脚本做三件事：`git fetch debian` → `git merge --ff-only debian/main` → `git push origin main`。

如果只想拉代码不推送：

```powershell
git -C C:\Users\mryao\Documents\serverManager pull --ff-only debian main
```

> 首次在 Windows 上推 GitHub 会弹出凭据登录（Git Credential Manager），之后免密。
> Debian 侧没有 GitHub 密钥、没有 remote，无法主动碰你的 GitHub。


## 路线图

- **P1（当前）**：本地文件任务通道 + 工具循环 + 沙箱 + 代理策略 + 审计
- **P2**：`call_agent`（接 Codex CLI 当编码工人）、任务状态机/重试、审批流（邮件/QQ 回复 `approve <id>`）
- **P3**：云 hub（任务 API + 队列 + worker 注册）、邮箱通道（IMAP IDLE）、多工人
- **P4**：QQ 通道、监控面板、按能力标签路由

## 工作约定（2026-12-09 用户确认）

- **不建自动同步任务**：代码同步由用户口头触发（"同步一下"），收到后执行
  `deploy\sync-to-github.ps1`（Debian → Windows 快进合并，然后尝试推 GitHub）。
- 推 GitHub 需要 Windows 的 GitHub SSH 公钥已加入账号；未加入时只完成"同步到 Windows"部分。
- Debian 上不保存任何 GitHub 凭据；推送只由 Windows 完成。

## 安全注意

- DeepSeek API Key 曾出现在聊天记录中，**建议轮换**；轮换后只需更新 `/etc/serverManager/proxy.env` 并 `systemctl restart sm-proxy`。
- 不要把任何 Windows 凭据、ssh 私钥放进 `/srv/agentbox` 或本仓库。
- 新增白名单域名时，在 `/etc/serverManager/proxy.env` 的 `ALLOW_ANY_HOSTS` 里追加（逗号分隔）并重启 `sm-proxy`。
- 查看服务日志：`sudo journalctl -u sm-butler -f`（普通用户需在 `systemd-journal` 组，安装脚本可加入）。

## P1 验证记录（2026-12-09）

| 验证项 | 结果 |
|---|---|
| 管家常驻 + 任务通道（inbox/outbox） | ✅ `sm_task.py` 提交后 2–4 秒返回结果 |
| 系统资源查询任务 | ✅ 正确读取 CPU/内存/磁盘并中文总结 |
| shell 子进程联网 | ✅ 失败（`curl: (6) Could not resolve host`，无 DNS/无外网） |
| `http_fetch` 白名单外 GET（只读） | ✅ 允许，成功取到 debian.org 页面 title |
| `http_fetch` 白名单外 POST（写入） | ✅ 出口代理返回 `403 method_not_allowed_outside_whitelist`，请求未发出 |
| 白名单域名任意方法 | ✅ `api.deepseek.com` 的 LLM 调用正常 |
| 管家进程 env 是否含 API Key | ✅ 不含（Key 只在 `smproxy` 进程） |
| 沙箱网络过滤 | ✅ `IPAddressDeny=0.0.0.0/0 ::/0` + `IPAddressAllow=127.0.0.1 ::1`（只写 Allow 不生效，必须配 Deny） |


## 云中转：极简端口转发（P2 基础）

云服务器上**不安装任何转发服务**：直接用 sshd 的端口转发（systemd 托管的反向隧道）把
`云:0.0.0.0:8443` 透传到 Debian `127.0.0.1:5180`，TLS 也由 Debian 的消息服务终结。
云上内存增量约等于 0（只有 sshd + ufw）。

- 云 sshd：`GatewayPorts clientspecified`；tunnel 用户 `permitlisten="0.0.0.0:8443"`（只能监听这一个端口）
- 云 ufw：放行 `22`、`8443`
- **阿里云安全组**：还需在控制台入方向放行 TCP `8443`（否则外网不通，实测只有 22 可达）
- Debian 自签名证书：`/etc/serverManager/tls/`（IP SAN = 39.96.200.248），Android App 固定该证书

### 旧说明（历史）
）

Debian 作为集群中心常驻在线，云服务器只做"消息出入口/转发"：

```
Android App ──HTTPS──▶ 云 39.96.200.248（Caddy + TLS，待建）
                         │ 127.0.0.1:8444
                         │ SSH 反向隧道（Debian 主动出站，systemd 托管）
                         ▼
                    Debian 127.0.0.1:5180（Console 后端，待建）
```

- Debian 服务：`sm-tunnel.service`（systemd，`Restart=always`，`ServerAliveInterval=30`，开机自启，resume 后重建）
- 云上受限账号：`tunnel`（仅允许转发 `127.0.0.1:8444`，禁 shell/pty/agent/X11 转发，强制 nologin）
- 云上 sshd 已加固：仅密钥登录（`PasswordAuthentication no`），ufw 仅放行 22
- 云上隧道端口只绑回环：公网不可直接访问 8444；将来由 Caddy 以 8443 TLS 对外
- 排障：`systemctl status sm-tunnel`、`sudo journalctl -u sm-tunnel -f`；云上 `ss -lnt | grep 8444`

> 注意：后端监听端口约定为 Debian `127.0.0.1:5180`；云上 ufw 在 Caddy 就绪后追加放行 8443。

## P1：Console 消息服务（Debian 侧）

- 服务：`sm-console.service`（用户 `smweb`），监听 `127.0.0.1:5180`（TLS 自签名）
- 公网入口：`https://39.96.200.248:8443/`（云 sshd 端口转发 → 隧道 → 本服务，云上零额外进程）
- 数据：Debian MySQL `servermanager` 库（`conversations` / `messages` / `tasks`）
- 鉴权：Bearer token = `/etc/serverManager/console.env` 的 `SM_CONSOLE_TOKEN`
- 手机端：内置聊天 Web 界面（后续 Android WebView 壳直接加载该地址；需信任自签名证书）

### API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 聊天 Web 界面 |
| GET | `/api/health` | 健康检查（无需鉴权） |
| POST | `/api/conversations` | 新建会话 |
| GET | `/api/conversations` | 会话列表 |
| GET | `/api/conversations/{id}/messages` | 历史消息 |
| POST | `/api/conversations/{id}/messages` | 发消息（自动投递给管家） |
| GET | `/api/tasks/{task_id}/events` | SSE：实时思考过程 + 最终结果 |

### 运维

```bash
systemctl status sm-console sm-tunnel sm-butler
sudo journalctl -u sm-console -f
sudo grep SM_CONSOLE_TOKEN /etc/serverManager/console.env   # 查看访问令牌
```
