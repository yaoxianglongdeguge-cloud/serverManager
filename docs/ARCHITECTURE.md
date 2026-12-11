# 架构说明（代码结构）

```
serverManager/
├── agent/                      # 管家进程（本文件说明重点）
│   ├── butler.py               # 组合根：只保留服务循环 + 任务编排（~150 行）
│   ├── core/                   # agent 核心包
│   │   ├── config.py           # 统一环境变量/路径处理器（唯一读取 env 的地方）
│   │   ├── prompts.py          # 所有提示词（系统提示/模式/规划器/子代理）
│   │   ├── policy.py           # 命令策略：危险命令拦截 + 只读/变更判断
│   │   ├── redact.py          # 敏感内容脱敏（读得到但不回显）
│   │   ├── audit.py            # 审计 JSONL
│   │   ├── usage.py            # token/费用统计
│   │   ├── skills.py           # 技能库加载
│   │   ├── context.py          # 上下文工程（MACHINE.md 注入、压缩）
│   │   ├── state.py            # 进程内任务状态
│   │   ├── llm.py              # LLM 客户端 + 流式调用
│   │   ├── planner.py          # 规划器
│   │   ├── delegate.py         # 子代理
│   │   ├── loop.py             # 执行循环 + 监督门禁 + 工具分发
│   │   ├── memory/           # 记忆模块（可拔插后端）
│   │   │   ├── base.py         # MemoryBackend 接口
│   │   │   ├── sqlite_backend.py # SQLite + FTS5（默认）
│   │   │   ├── __init__.py     # 统一接口 + 后端注册表
│   │   │   └── autofacts.py    # 任务后自动事实抽取（trust 策略）
│   │   └── tools/              # 工具包（按类别拆分）
│   │       ├── __init__.py     # 注册表：TOOLS / DISPATCH / PARALLEL_SAFE
│   │       ├── paths.py        # read_path / safe_path / truncate_output
│   │       ├── shell.py        # shell
│   │       ├── files.py        # read / write_file / edit / list_dir / glob / grep
│   │       ├── net.py          # http_fetch
│   │       ├── memtools.py     # remember / recall / forget
│   │       ├── skill_tool.py   # skill
│   │       ├── todo_tool.py    # todo_write
│   │       ├── admin_tool.py   # admin（完全模式）
│   │       ├── probe_tool.py   # probe（机器探针）
│   │       └── disk_report.py  # disk_report
│   ├── probe.py                # 机器信息采集（提供给 probe_tool）
│   ├── memory.py               # SQLite 长期记忆
│   ├── supervisor.py           # 独立监督者（独立服务）
│   ├── admind.py               # 受控提权 apt（独立服务）
│   ├── proxy.py                # LLM/出口代理（独立服务）
│   ├── mailgw.py               # 邮件通道（独立服务）
│   └── sm_task.py              # 命令行任务提交
├── console/                    # 消息服务（FastAPI + MySQL + SSE）+ 手机 Web 界面
├── skills/                     # 运维技能（Markdown runbook）
├── deploy/                     # systemd 单元与部署脚本
├── android/                    # Android WebView 壳
├── tests/                      # 能力/回归测试
└── docs/                       # 文档
```

## 依赖方向（单向，避免循环）

```
config  ← 一切（叶子模块，唯一读 env）
prompts ← prompts 只依赖 config
policy  ← 独立
audit/usage/skills/context/state ← 只依赖 config（或彼此无依赖）
llm ← config + audit
planner ← config + prompts + llm
tools/* ← config + policy + paths + (memory/probe/skills)
tools/__init__ ← 汇总所有工具，形成 TOOLS/DISPATCH
delegate ← tools（懒加载）+ loop（懒加载，避免循环）
loop ← config/prompts/audit/usage/context/skills/tools/state/llm/policy
butler.py ← 上述模块（组合根）
```

## 加东西时改哪里

| 想做的事 | 改哪里 |
|---|---|
| 加环境变量/调参数 | `core/config.py` |
| 改提示词/规则 | `core/prompts.py` |
| 加一个工具 | `core/tools/xxx.py` + 在 `core/tools/__init__.py` 的 TOOLS/DISPATCH 注册 |
| 改命令拦截策略 | `core/policy.py` |
| 改执行循环/验证逻辑 | `core/loop.py` |
| 加/换记忆后端 | `core/memory/`（实现 MemoryBackend + register_backend） |
| 改记忆召回/摘要策略 | `core/memory/sqlite_backend.py` / `console/main.py` |
| 改规划策略 | `core/planner.py` |
| 加技能 | 在 `skills/` 新建 `.md` |
| 改入口服务循环 | `agent/butler.py` |
| 改网络/沙箱/权限 | `deploy/*.service` + `deploy/sm-egress-sync.sh` |

## 服务入口

| 服务 | 入口文件 | 运行身份 |
|---|---|---|
| sm-butler（标准） | `agent/butler.py` | agentbot（沙箱） |
| sm-butler-full（完全） | `agent/butler.py`（SM_MODE=full） | root（网络仍受限） |
| sm-supervisor | `agent/supervisor.py` | root（仅回环） |
| sm-admind | `agent/admind.py` | root（unix socket） |
| sm-proxy | `agent/proxy.py` | smproxy（持有 key） |
| sm-console | `console/main.py` | smweb |
| sm-mailgw | `agent/mailgw.py` | smgw |
| sm-tunnel | ssh -R | mryao |

## 一次任务的数据流

```
inbox/<id>.json → butler.main() → run_task()
  → planner（复杂任务拆步骤）
  → loop.execute_loop()
      → llm.call_model（流式 delta 写审计）
      → tools.DISPATCH[name](**args)   # 执行前经 supervisor 门禁
      → 结果回喂模型，循环
  → outbox/<id>.json + audit/<id>.jsonl + memory.record_task()
```

> 注：sandbox 需要在 `sm-butler.service` 放行 `AF_NETLINK`，否则 `ip`/`ss`（probe/network）不可用。


## 记忆与上下文压缩（2026-12-10）

- **记忆可拔插**：`core/memory/` 定义 `MemoryBackend` 接口 + 后端注册表；默认 `sqlite`。
  切换：`SM_MEMORY_BACKEND=<名字>`；新增后端只需实现接口并 `register_backend()`，agent 核心不改。
- **SQLite 后端**：facts（key 唯一、trust 标记）+ tasks 历史 + **FTS5(trigram) 全文索引**；
  中文子串检索走 BM25，短词自动回退 LIKE；`build_context` 只注入 trusted=1 的事实。
- **滚动摘要（压缩）**：消息超过 `SM_SUMMARY_TRIGGER`（默认 30）时，把较早消息压缩进
  `conversations.summary`（保留最近 `SM_SUMMARY_KEEP` 条原文）；`build_prompt` = 摘要 + 最近消息 + 跨会话尾部。
  摘要由本地 LLM 代理生成（`SM_SUMMARY_MODEL`，默认 deepseek-chat），失败不影响主流程。

## 安全：敏感内容脱敏（2026-12-10）

`core/redact.py`：敏感文件只返回元信息；普通文本里的密钥样式替换为 `***`；
接入 `core/tools/{files,shell,net}.py`（子代理同源生效）。历史数据用
`tools/cleanup-redact-history.py` 一次性清理（审计 JSONL / 记忆 / MySQL）。

## 记忆自动增长 + 任务内缓存（2026-12-10）

- `core/memory/autofacts.py`：任务结束后抽取稳定事实；user→trust=1、observed→trust=0；密钥样式丢弃。
  butler 在 `record_task` 之后调用（失败不影响任务，outbox 先写、事实随后 1~2s 落库）。
- `core/loop.py`：`probe` 任务内缓存（`PROBE_CACHE_SEC`，默认 30s；`detail=true` 不缓存），
  审计记录 `probe_cache_hit`。

## 安全模型（2026-12-11）：网络白名单 + 其余黑名单

- 网络：白名单不变（nft/出口代理/监督者网络写规则）。
- 非网络：默认允许，只禁止 6 类红线（提权/网络边界/绕过监督/持久化/灾难磁盘与关键数据/电源内核挂载）。
- `core/policy.py` 的 `HARD_DENY` 与 `supervisor.py` 的红线列表需同步维护；
  `loop.py` 的监督者不可用兜底也复用 `hard_deny_reason`（fail-closed 只针对红线）。
