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

## 权限模式（标准 / 完全）

App 输入框左侧的「标准 / 完全权限」按钮可切换，任务会路由到对应管家：

| 模式 | 运行身份 | 能力 | 网络 |
|---|---|---|---|
| 标准（默认） | `agentbot`（沙箱） | 只读运维（systemctl status/journalctl/ss/df…）、工作区读写、只读上网 | 无外网，只能走 `http_fetch`（非白名单仅 GET/HEAD） |
| 完全权限 | `root`（`sm-butler-full`） | 任意文件读写、`systemctl` 启停/重启、以 root 运行命令、装软件（经 `sm-admind` 的 apt） | **仍无外网**（cgroup 限制），联网必须走工具 |

- 网络写能力始终受限：白名单域名（api.deepseek.com）任意方法，其它站点只读；shell/root 进程都拿不到外网。
- `sm-admind`（root，unix socket `/run/sm-admind.sock`）只接受白名单 apt 动作，包名严格校验，全部写审计 `/var/log/sm-admind.jsonl`。
- 标准管家与完全权限管家各自处理 `mode` 匹配的任务，审计记录在 `/srv/agentbox/audit/`。
- App 端：切换按钮 → 任务 JSON 带 `mode` 字段 → 对应管家执行。

### 服务清单

| 服务 | 用户 | 作用 |
|---|---|---|
| `sm-proxy` | smproxy | LLM 代理 + 出口策略代（Key 不裸露） |
| `sm-butler` | agentbot | 标准模式管家（沙箱） |
| `sm-butler-full` | root | 完全权限管家（网络仍受限） |
| `sm-admind` | root | 受控提权（apt/软件包，审计） |
| `sm-console` | smweb | 消息服务（TLS 5180，MySQL，SSE） |
| `sm-tunnel` | mryao | 反向隧道（云 8443 → Debian 5180） |
| `sm-mailgw` | smgw | 邮件通道（备用） |

## 网络策略：读白名单（2026-12-09 调整）

管家的 shell/进程树现在可以**访问一批只读用途的目的地**，其余外网一律丢包：

| 允许 | 说明 |
|---|---|
| DNS（53） | 域名解析 |
| `/etc/serverManager/egress-allowlist.conf` 中的域名 | 固定列表：Debian/Ubuntu 软件源、PyPI、npm、GitHub/GitLab、DeepSeek API 等 |
| **apt 源主机（自动）** | 脚本会解析 `/etc/apt/sources.list*` 里的主机并自动加入白名单，保证 apt 可用 |
| 任意网站的 **GET/HEAD** | 通过 `http_fetch` 工具（应用层方法校验，白名单外只读） |
| **禁止** | 白名单以外的任何直连（shell/curl/程序都超时） |

实现：
- `nftables` 表 `inet sm_egress`，用 `socket cgroupv2` **精确匹配两个管家服务**（标准/完全），其它进程不受影响；
- `sm-egress-sync.timer` 每 10 分钟刷新解析 IP；两个管家单元 `ExecStartPost` 在启动时立即刷新（nft 规则里的 cgroup ID 会随服务重启变化）；
- 新增域名：编辑 `/etc/serverManager/egress-allowlist.conf` 后 `systemctl start sm-egress-sync.service`。

> 注意：这是"目的地白名单"，不区分 HTTP 方法。因此向**白名单站点**发 POST 理论上可行，但这些站点（软件源/PyPI/GitHub 只读用途）本身没有本机凭据，风险低；白名单外的写入完全不可能（连不上）。若以后需要严格方法级限制，可再加 MITM 代理。

## 管家 v2：规划 / 执行 / 验证（2026-12-09）

BUTLER 从"单循环 + 4 工具"升级为工业级结构：

| 能力 | 说明 |
|---|---|
| 规划 | 复杂任务先由 `deepseek-reasoner` 规划器拆 3~8 步 → 注入执行器 → `todo_write` 跟踪勾选 |
| 验证 | 有写操作/变更命令后，强制自检（重读文件、跑检查、看服务状态）才能收尾，并附证据 |
| 工具 | `read`(行号/分页)、`edit`(精确替换)、`write_file`、`grep`、`glob`、`shell`(cwd/timeout)、`list_dir`、`http_fetch`、`skill`、`todo_write`、`delegate`、`remember/recall/forget`、`admin`(完全模式) |
| 子代理 | `delegate` 独立上下文并行干活，主代理只汇总 |
| 技能库 | `/srv/serverManager/skills/*.md` 按需加载（内置：系统巡检/服务排障/日志分析/部署服务） |
| 流式输出 | 模型 token 级写入审计 `delta`，App 实时打字机显示 |
| 用量 | 每任务 token 输入/输出 + 预估费用（写入 outbox / MySQL / App 完成提示） |
| 取消 | App「停止」→ `/api/tasks/{id}/cancel` → `/srv/agentbox/cancel/<id>` → 管家步间中止 |
| 上下文压缩 | 会话超 110K 字符时自动压缩早期工具输出，控制 token 成本 |
| 并行工具 | 只读工具 + 只读 shell + 子代理同一步并行执行 |

成本参考：简单查询约 ¥0.01~0.03/任务；复杂分析 20 步约 ¥0.3~0.9（已加压缩，后续可再优化）。

## 推理强度（2026-12-09 新增）

App 输入框左侧「推理:标准」按钮循环切换三档，任务 JSON 带 `reasoning` 字段：

| 档位 | 规划器 | 最大步数 | 费用预算 | 适用 |
|---|---|---|---|---|
| 快速 fast | 跳过 | 16 | ¥0.3 | 简单查询、只读速查 |
| 标准 standard | 复杂任务启用 | 32 | ¥1.0 | 日常任务（默认） |
| 深度 deep | 复杂任务启用 | 28 | ¥2.5 | 诊断/分析/部署，更严谨自检 |

超预算或步数用尽会**强制收尾**（基于已有信息给出结论并说明未完成项），不会丢结果。

## 自举实验（2026-12-09）

给完全权限管家一个自举任务："在你的副本里实现 disk_report 高级工具，自测并生成 diff，不要动正式目录、不要重启服务"。

结果：管家在 `/srv/agentbox/work/selfdev/` 完成全部实现（新增 170 行 + 自测脚本 + diff），并验证了未改正式目录、未重启服务。人工审查发现 1 处边界问题（`du` 遇权限拒绝返回非 0 会丢输出），修正后合入正式代码并通过测试（2 步 / ¥0.016）。

> 结论：AI 能自举改代码，但审查不可省——它实现的"正常路径"是对的，边界情况仍需人把关。

### 新增工具（自举产物）

`disk_report(top_n=5)`：只读返回各挂载点容量/已用/可用/使用率、根分区 inode 使用率、根分区 Top N 目录、告警列表；已注册进 TOOLS/DISPATCH，仅用 df/du//proc，无 sudo。

## 独立监督者（sm-supervisor，放宽版 2026-12-09）

管家执行**高风险动作前**先向独立监督者报备（AF_UNIX `/run/sm-supervisor.sock`）。
用户设定：这台机器可重装，**本机操作基本放行，唯一严格红线是"网络写/数据外传"**。

### 硬红线（确定性规则拒绝，零延迟、不调模型）

| 类别 | 例子 |
|---|---|
| 网络写/外传 | `curl -X POST`/`--data`/上传、`wget --post-data`、非白名单 `http_fetch` 写方法、脚本里 `requests.post`/`urlopen(data)`/`fetch()`、`scp/ssh/rsync/nc/socat`、`git push`、`openssl s_client`、base64 管道外发 |
| 绕过监督 | 停用/禁用/删除 `sm-supervisor` 或管家组件、改其单元文件、改/删审计、改 `nft/ufw/sshd` 配置 |
| 持久化后门 | `crontab`、`systemctl enable`、`systemd-run`、`authorized_keys`、`.bashrc/.profile` 追加、账户变更 |
| 灾难磁盘操作 | `mkfs/fdisk/parted/wipefs/shred`、`dd if=`、`rm -rf /`（系统根） |

### 放宽（放行 + 审计）

读写任意本机文件（含 `/etc/serverManager/*.env` 等敏感配置）、`systemctl` 启停/重启、
`apt/pip` 装软件、改系统配置、工作区任意操作、只读网络。

### 判定原理

- 规则分级为主：命中红线 → deny；其余 → allow（low/medium，记录审计）；
- LLM 仅作为"规则未覆盖的歧义"兜底（当前很少触发）；
- 监督者不可用 → 高风险动作 fail-closed；
- 裁决写入 `/srv/agentbox/audit/supervisor.jsonl`，App 思考面板显示 🛡 通过/拒绝。

实测（28 个用例）：13 类网络写/绕过/持久化/灾难操作全部拒绝；读写本机文件、重启服务、
装软件、读密钥、只读查询全部放行；`node fetch`/`python requests`/`curl -d` 等脚本化外发也能拦住。


## 对话上下文与指代（2026-12-09）

- 任务上下文 = **本会话最近 20 条消息** + **最近 3 个其他会话各 4 条尾部**（帮助跨窗口短指代）；
- 系统提示新增规则：极短指代（“C吧”“就那个”“第一个”）找不到对应选项时，**必须澄清、不许臆测执行**；
- 注意：App 管家与外部聊天窗口不共享记忆；想让管家知道的结论，要么发进 App 会话，要么让它 remember 存为长期事实。


## 电脑管理：结构化机器探针 probe（2026-12-10）

管家从"系统状态"升级为**整机信息**：所有信息通过只读探针采集，结构化返回、自动存档、支持变化检测。

| area | 内容 |
|---|---|
| system | OS/内核/CPU/内存/负载/启动参数/虚拟化 |
| hardware | CPU/主板/BIOS/PCI/USB/GPU/温度/风扇/电池/SMART |
| network | 网卡(状态/速率/双工/驱动/错误计数/WiFi SSID与信号)/地址/路由/DNS/监听端口/连接/邻居/防火墙 |
| storage | 挂载/容量/inode/块设备/IO/RAID/LVM |
| service | 运行服务/失败单元/timer/socket |
| package | 已装包/可升级/安全更新/仓库 |
| security | 监听面/失败登录/sudo/SSH 配置/防火墙/证书 |
| logs | journal 错误/内核日志/OOM |
| cron | crontab/系统定时/rc.local |
| power | 电池/AC/温度 |
| cert | TLS 证书与到期 |
| inventory | 全量快照 + 与上次快照的差异（变化检测），自动生成 MACHINE.md 机器档案 |

- 完整数据存档：`/srv/agentbox/probe/<area>-<ts>.json`；快照：`/srv/agentbox/inventory/`；
- `MACHINE.md` 在任务开头自动注入（主机/网卡/存储/服务概况/职责约定）；
- 技能同步更新：`system-inspection`（改用 probe）、`network-diagnostics`（新增）。

## 记忆与压缩（可拔插）

- 记忆后端可拔插：`SM_MEMORY_BACKEND=sqlite`（默认）；新增后端实现 `core/memory/base.MemoryBackend` 并注册即可。
- SQLite 后端：facts + tasks + FTS5(trigram) 中文全文检索（BM25）+ LIKE 兜底；只注入可信事实。
- 上下文压缩：会话消息超过 30 条自动滚动摘要（`SM_SUMMARY_TRIGGER`），保留最近 12 条原文（`SM_SUMMARY_KEEP`）；
  摘要服务用本地 LLM 代理（`SM_SUMMARY_MODEL`）。

## 安全：敏感内容脱敏（可读但不可回显）

- 敏感文件（`/etc/serverManager/*.env`、`tls/key.pem`、`/etc/shadow`、`~/.ssh/*`、私钥等）
  **不返回内容**，只返回元信息（存在性/大小/权限/修改时间）；
- 普通输出中的密钥样式（`KEY=xxx`、`sk-xxx`、`Bearer xxx`、PRIVATE KEY 块、超长 hex）
  自动替换为 `***`；
- 覆盖 `read` / `grep` / `shell` / `http_fetch`，子代理（delegate）同源生效；
- 配置：`SM_REDACT=0` 可关闭（不建议）；
- 历史泄露清理工具：`tools/cleanup-redact-history.py`（审计/记忆/MySQL）。

## 记忆自动增长 + 任务内缓存

- **自动事实抽取**：每个任务结束后，用便宜模型从（任务, 结果）抽取 ≤5 条稳定事实：
  用户明确说过的 → `trust=1`（会注入上下文）；工具观察到的 → `trust=0`（可检索、不自动注入）；
  含密钥样式的条目直接丢弃。配置：`SM_AUTO_FACTS=0` 关闭，`SM_AUTO_FACTS_MODEL` 指定模型。
- **任务内 probe 缓存**：同一任务 30 秒内重复 `probe` 同区域直接复用（`detail=true` 不缓存），
  减少重复采集；配置：`SM_PROBE_CACHE_SEC`（0 关闭）。

## 安全模型（2026-12-11）：网络白名单 + 其余黑名单

- **网络**：严格白名单不变（nftables 出口白名单、出口代理、监督者网络写规则）。
- **非网络**：默认允许（读写文件、启停服务、装软件、改系统配置……），
  只有明确红线禁止；没想到的操作默认放行（标准模式由沙箱兜底只读，完整模式 root 放行）。
- **红线**（绝对禁止，命中即拒绝并审计）：
  1. 提权（sudo/su/doas/pkexec 等）
  2. 网络边界（防火墙/路由/DNS/内核网络参数）
  3. 绕过监督、篡改审计、修改管家组件
  4. 持久化后门（crontab 写入/开机自启/授权密钥/shell 启动脚本）
  5. 灾难磁盘与关键数据删除（mkfs/fdisk/dd 写盘/rm -rf 系统或关键数据目录）
  6. 电源/内核/挂载（关机重启、内核模块、mount/umount/swapoff）
- 代码位置：`agent/core/policy.py`（HARD_DENY）、`agent/supervisor.py`（红线规则），两处需同步维护。
