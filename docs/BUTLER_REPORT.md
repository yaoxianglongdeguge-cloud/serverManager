# 管家（serverManager Agent）技术报告

> 版本：2026-12 当前线上状态（提交 `a18cd26` 之后的部署）
> 主机：Debian 13（`10.66.66.2`，i5-8250U / 16GB）
> 定位：**运行在 Debian 上的常驻运维管家**——通过网页/手机 App/邮件接收任务，自主规划、执行、验证并把结果交回；同时承担这台机器的日常巡检、备份、告警与多机集群接入。

---

## 一、总体组成

```
                 ┌──────────── 输入通道 ────────────┐
                 │ Web/App(console) │ 邮件(mailgw) │ CLI(sm_task) │
                 └────────┬─────────┴──────┬───────┴──────┬───────┘
                          ▼                ▼              ▼
                  ┌──────────────────────────────────────────┐
                  │  butler 主循环（标准 agentbot / 完整 root） │
                  │  planner → llm → tools → 监督者 → 验证     │
                  └──────┬────────────┬────────────┬──────────┘
                         ▼            ▼            ▼
                  ┌──────────┐ ┌──────────┐ ┌─────────────┐
                  │ core/*   │ │ core/    │ │ 独立服务     │
                  │ 配置/提示 │ │ tools/*  │ │ supervisor  │
                  │ 审计/记忆 │ │ 17 个工具 │ │ admind/proxy│
                  └──────────┘ └──────────┘ │ maild/approved│
                                            └─────────────┘
        数据与状态：/srv/agentbox（文件协议）＋ MySQL（会话）＋ /etc/serverManager（配置）
        网络出口：nftables cgroup 白名单 ＋ 出口代理 ＋ 云端反向隧道 ＋ Tailscale 集群
```

### 组成清单

| 层 | 组件 | 位置 | 运行身份 | 目的 |
|---|---|---|---|---|
| 入口服务 | `sm-butler` | systemd | agentbot（沙箱） | 处理标准模式任务 |
| 入口服务 | `sm-butler-full` | systemd | root（网络仍受限） | 处理完整权限任务 |
| 消息服务 | `sm-console` | systemd | smweb | HTTPS API + 手机页面 + SSE + MySQL 持久化 |
| LLM/出口代理 | `sm-proxy` | systemd | smproxy | 8787 注入 DeepSeek key；8788 出口策略代理 |
| 独立监督者 | `sm-supervisor` | systemd | root | 工具执行前裁决（unix socket，fail-closed） |
| 提权助手 | `sm-admind` | systemd | root | 受控 apt 安装/更新（unix socket） |
| 发信助手 | `sm-maild` | systemd | root | 沙箱内管家可发邮件（unix socket，含附件） |
| 审批执行器 | `sm-approved` | systemd | root | 用户批准后执行 root 操作（unix socket 目录协议） |
| 邮件网关 | `sm-mailgw` | systemd | smgw | QQ IMAP 收任务 + 回信 |
| 隧道 | `sm-tunnel` | systemd | mryao | 反向 SSH：云 8443 → 本机 5180 |
| 网络同步 | `sm-egress-sync.timer` | systemd | root | 每 10 分钟重建 nft 出口白名单 |
| 备份 | `sm-backup.timer` | systemd | root | 每日 03:30 备份 |
| 巡检 | `sm-healthcheck-watch.timer` | systemd | root | 每 10 分钟自检 + 告警（防抖） |
| 代码根 | `agent/butler.py` | 文件 | — | 组合根：服务循环 + 任务编排（约 150 行） |
| 核心包 | `agent/core/*` | 文件 | — | config/prompts/policy/audit/usage/skills/context/state/llm/planner/delegate/loop |
| 工具包 | `agent/core/tools/*` | 文件 | — | 17 个工具 + 注册表/路径/脱敏/缓存 |
| 记忆包 | `agent/core/memory/*` | 文件 | — | 可拔插后端（默认 SQLite+FTS5）+ 自动事实抽取 |
| 机器探针 | `agent/probe.py` | 文件 | — | 12 领域机器信息采集（psutil 优先） |
| 安全 | `agent/core/redact.py` | 文件 | — | 敏感内容脱敏 |
| 客户端 | `console/index.html` | 文件 | — | DeepSeek 风格单页 UI（含审批卡片） |
| 客户端 | Android App | 目录 | — | WebView 壳 + 证书固定 |
| 数据 | `/srv/agentbox` | 文件 | agentbot | inbox/outbox/work/audit/memory/inventory/probe/cancel/approvals/alert |
| 数据 | MySQL `servermanager` | DB | smapp | conversations / messages / tasks |
| 配置 | `/etc/serverManager/*.env` | 文件 | root | proxy/mail/db/console/proxy 配置 |
| 集群 | Headscale | 云 8080 | root | 多机 tailnet 控制面（内嵌 DERP） |

---

## 二、各组成部分的目的与功能实现

### 1. 任务输入通道

- **Web/App**：`sm-console` 提供 `POST /api/conversations/{cid}/messages`，先写 MySQL（user 消息 + task 行），再把任务写成 `/srv/agentbox/inbox/<task_id>.json`（字段：id/task/mode/reasoning）；前端用 SSE 看实时进度，断线后改为轮询。
- **邮件**：`sm-mailgw` 每 10 秒 IMAP 拉取自己邮箱，白名单发件人 + `[SM]` 标签命中则写 inbox；结果用 IMAP APPEND/SMTP 回信，带 `X-SM-Gateway` 头防回环。
- **CLI**：`agent/sm_task.py` 写 inbox 并等 outbox（运维自测用）。
- **模式路由**：inbox 任务带 `mode=standard|full`，由两个 butler 服务各自认领（文件级隔离，互不抢任务）。

### 2. 执行循环（`core/loop.py`，约 270 行）

1. 组装系统提示：`SYSTEM_PROMPT` + 模式说明 + 技能清单 + `AGENTS.md`/`MACHINE.md` + 记忆上下文（`memory.build_context`）；
2. 每步：预算检查 → 取消检查 → 超时检查 → 上下文压缩（`compact_messages`）→ 调模型（流式，delta 写审计）→ 无工具调用则自检收尾；
3. 工具调用：先查 `DISPATCH`，再经**监督者**裁决；只读工具并行（线程池最多 4），变更类串行；
4. 自检收尾：变更过且未验证 → 追加"验证"提示（最多一次）；计划未完成 → 追加"待办"提示（最多一次）；连续被拒 2 次 → 追加"停止尝试"提示；
5. 结束条件：正常 done / 预算 budget / 取消 canceled / 超时 timeout / 模型错 llm_error / 步数用尽 max_steps（强制模型基于已有信息总结）。

### 3. 推理分档与预算

| 档位 | 步数上限 | 费用预算 | 适用 |
|---|---|---|---|
| fast | 16 | ¥0.3 | 简单问答 |
| standard | 32 | ¥1.0 | 常规运维 |
| deep | 28 | ¥2.5 | 复杂诊断 |

另有全局：单任务 900 秒、单次 shell 180 秒、输出截断 12000 字符。
**每日预算**（新增）：软上限 ¥5（超了新任务自动降 fast + 邮件提醒），硬上限 ¥10（拒绝执行）。

### 4. 工具系统（17 个）

| 工具 | 实现要点 |
|---|---|
| shell | bash -lc，白名单 env，输出脱敏+截断，标准模式下 root 操作触发**人工审批**（可降级执行） |
| read / write_file / edit / list_dir / glob / grep | 读任意路径；写默认允许（沙箱兜底）；grep 跳过敏感文件；输出脱敏 |
| probe | 调用 `probe.py`，12 领域；psutil 优先；任务内 30 秒缓存 |
| disk_report | 挂载点/inode/Top 目录（自举工具） |
| http_fetch | 经出口代理；白名单外仅 GET/HEAD |
| remember / recall / forget | 记忆读写（可信度标记） |
| skill | 加载 `skills/*.md` 运维 runbook |
| todo_write | 计划清单（写入 `_CURRENT`） |
| admin | 经 sm-admind 装软件（完整模式） |
| delegate | 子代理（独立上下文，懒加载避免循环依赖） |
| send_mail | 经 sm-maild 发邮件（可带附件，收件人白名单） |

### 5. 安全边界（监督者 + 两层策略）

- **监督者**（独立 root 进程，unix socket `/run/sm-supervisor.sock`）：规则裁决，零延迟、零模型成本；不可用时管家侧 fail-closed（只对红线）；
- **红线（当前模型）**：
  1. **攻击/入侵外部主机**：扫描/爆破/漏洞利用工具、对非白名单主机的 ssh/scp/nc、端口扫描循环；
  2. **对外发消息/发数据**：任意外部 POST/上传、IM/Webhook/社交 API、邮件发送（除 send_mail 白名单）、git push、smtplib、base64 管道外传、裸 socket；
  3. **执行边界**：禁止改监督者/策略/审计/nft 白名单；
  4. **灾难自毁**：`rm -rf /`、删除关键系统/数据目录、格式化写盘。
- **从机白名单**（`/etc/serverManager/slave-hosts.conf`）：网段/主机名命中则允许 SSH/scp/curl 等（不受网络写红线），并自动加入 nft 出口白名单；
- **人工审批**：标准模式需 root 的操作 → 写审批请求 → App 弹卡片 → 用户"允许/拒绝" → `sm-approved` 以 root 执行（决定文件必须 smweb 属主，管家无法自批）。

### 6. 网络出口控制

- **nftables** `inet sm_egress`：按 cgroup 匹配只限制 butler 服务的**出站**；允许 loopback、DNS、允许集合（域名解析 IP + apt 源 + 从机白名单）；其余 drop；
- **出口代理 8788**：白名单域名任意方法，白名单外仅 GET/HEAD；
- **LLM 代理 8787**：注入 DeepSeek key，管家进程不持有密钥；
- **反向隧道**：Debian → 云 8443（HTTPS 控制台给外网手机）；
- **集群**：Tailscale（自建 Headscale 控制面）节点间 P2P，失败走 DERP 中继。

### 7. 记忆与上下文

- **可拔插后端**：`core/memory/base.py` 接口 + 注册表；默认 SQLite（facts/tasks + FTS5 trigram 全文索引，短词回退 LIKE）；
- **可信度**：user 来源 trust=1（注入上下文），observed=0（可检索不注入）；密钥样式直接丢弃；
- **自动事实抽取**：任务结束后用小模型抽 ≤5 条稳定事实；
- **滚动摘要**：会话消息 >30 条时压缩旧消息进 `conversations.summary`，保留最近 12 条原文；
- **MACHINE.md**：probe inventory 生成的机器档案，任务开头注入。

### 8. 可观测性与成本

- **审计**：每任务 `/srv/agentbox/audit/<task>.jsonl`（模型/工具/监督/计划/预算/记忆等事件）；监督者单独 `supervisor.jsonl`；
- **费用**：`Usage` 按 token 与定价估算每任务 `cost_cny`，入 outbox 与 MySQL；
- **健康检查**：18 组约 68 项检查（服务/端口/权限/网络/API/记忆/备份/集群…），nft 与外部网络检查带重试，瞬断降级为跳过，告警防抖（连续 2 次才发邮件）；
- **备份**：每日 03:30 文件（配置/审计/记忆快照/部署/文档）+ MySQL dump，保留 7 天，校验失败告警。

---

## 三、管家能力

| 能力 | 说明 | 成熟度 |
|---|---|---|
| 系统巡检 | probe 12 领域，生成 MACHINE.md，变化检测 | 高 |
| 状态问答 | 磁盘/内存/CPU/服务/网络/日志/证书/电源等 | 高 |
| 服务管理 | systemd 启停查（完整模式直接；标准模式审批） | 高 |
| 故障诊断 | 日志/进程/端口/网络/磁盘联合排查，给出证据 | 中高 |
| 部署与变更 | 写文件/装软件/改配置，改后强制验证 | 中高 |
| 备份与恢复 | 每日自动备份；恢复需人工按文档执行 | 中 |
| 监控告警 | 10 分钟巡检 + 邮件告警（防抖） | 高 |
| 记忆 | 自动抽取 + 检索 + 摘要，跨会话 | 中高 |
| 多机集群 | Tailscale/Headscale，SSH 调遣白名单主机 | 中 |
| 邮件通道 | 收任务/回信/主动发带附件邮件 | 中高 |
| 人工审批 | 标准模式 root 操作 App 审批 | 中 |
| 代码开发 | 能改本仓库代码并提 GitHub（本会话大量验证） | 中 |
| 手机端 | WebView App + 审批卡片 + 消息/思考回放 | 中高 |

---

## 四、管家边界

### 1. 硬边界（红线，命中即拒绝+审计）

- 攻击/入侵外部主机（扫描、爆破、漏洞利用、对非白名单主机远程连接）；
- 对外发送消息/数据（除邮件白名单和从机白名单场景）；
- 修改监督者/策略/审计/nft 白名单；
- 灾难自毁（rm -rf 系统根/关键数据、格式化写盘）。

### 2. 权限边界

- **标准模式**：agentbot 用户 + systemd 沙箱（系统目录只读、工作区可写、无 root）；能力受沙箱约束；
- **完整模式**：root，但网络出口仍受 nft 白名单与监督者约束；
- **网络**：管家只能访问白名单目的地的"读"；写操作仅限白名单站点/从机；
- **数据**：只能访问本机文件系统与自己的 MySQL 库；不能访问其他主机数据库（除非白名单从机显式允许）。

### 3. 不可绕过/失效安全

- 监督者不可用 → 红线动作 fail-closed；
- nft 同步失败 → 保留旧规则（不放开）；
- 备份/巡检失败 → 邮件告警；
- 人工审批超时 → 视为拒绝，明确报错（不静默）。

### 4. 明确不涉及

- Windows 主机（10.66.66.1）：无入站、无凭据、不参与集群；
- 内核/驱动/固件更新、桌面环境、其他用户账户；
- 用户个人文件（除任务显式指定路径）；
- 外部网站内容判断（只读抓取，不对外发言）；
- 其他机器上的业务数据（除非该机器在从机白名单且任务明确）。

---

## 五、与操作系统的嵌合程度

### 深度嵌合（可以直接影响系统行为）

| 嵌合点 | 方式 | 影响 |
|---|---|---|
| systemd | 13 个专属 unit + 2 类 timer | 服务自启/重启/依赖 |
| nftables | `inet sm_egress` 表 + cgroup 匹配 | 管家进程网络出口 |
| cgroup/沙箱 | unit 的 Protect*/Restrict*/ReadWritePaths | 文件与网络隔离 |
| 文件系统 | `/srv/agentbox` 全量、`/etc/serverManager` 读写、任意可读路径 | 任务状态/配置/审计 |
| MySQL | conversations/messages/tasks 表 | 会话与任务持久化 |
| 定时任务 | 备份/巡检/网络同步 timer | 日常运维自动化 |
| 云隧道 | ssh -R 8443 | 外网访问入口 |
| Tailscale | 节点入网 + P2P/DERP | 多机集群 |
| 邮件 | IMAP/SMTP 账号 | 任务通道与告警 |
| 审计 | JSONL 落盘 | 全程可追溯 |

### 中等嵌合（观察/受限操作）

- 用户级服务：记账项目（5172/8080/5173）、樱花穿透（natfrp/frpc）、MySQL、Ollama、RocketMQ —— 管家能查、能审批后启停，但不修改其业务数据；
- 系统软件包：仅通过 `sm-admind` 受控安装/更新；
- 其他用户与权限：不主动管理。

### 不涉及

- Windows 侧任何操作；
- 内核、硬件固件、BIOS；
- 其他机器上的服务与数据（白名单从机除外）；
- 未授权的外部网络内容。

---

## 六、已知限制与风险

1. **单点**：云 4Mbps + 单机 Debian；云挂则手机外网断（局域网/SSH 不受影响）；
2. **凭据历史**：DeepSeek key、云 root 密码、QQ 授权码曾在聊天中出现，建议轮换；
3. **证书续期**：Headscale TLS 证书 DNS-01 续期需阿里云 DNS AccessKey，到期待处理；
4. **模型能力**：DeepSeek 远程依赖；本地 7B 仅适合摘要/抽取/兜底（CPU 8 tok/s）；
5. **成本**：开发/长任务时单任务可达 ¥1~2；日常运维约 ¥0.1~0.5/天（已加每日预算保护）；
6. **审批覆盖**：目前只覆盖标准模式需 root 的 shell 操作，文件写入类未纳入。

---

## 七、运维速查

```bash
systemctl status sm-butler sm-console sm-proxy sm-supervisor sm-tunnel
bash /srv/serverManager/deploy/healthcheck.sh        # 完整自检
sudo bash /srv/serverManager/deploy/sm-backup.sh     # 手动备份
tail -20 /var/log/sm-healthcheck-watch.log           # 巡检历史
tail -10 /var/log/sm-alert.log                       # 告警发送记录
tail -5  /var/log/sm-backup.log                      # 备份记录
```

| 端口 | 服务 |
|---|---|
| 5180 | console（TLS，仅回环） |
| 8787 | LLM 代理 |
| 8788 | 出口策略代理 |
| 3306 | MySQL（局域网） |
| 8443 | 云端反向隧道入口 |
| 8080 | 云 Headscale 控制面（HTTPS） |
| 41641 | Tailscale（UDP） |

---

*报告基于当前线上部署整理；代码与配置以 `/srv/serverManager` 仓库为准（三端同步）。*
