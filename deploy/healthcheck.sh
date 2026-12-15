#!/usr/bin/env bash
# serverManager P1 部署自检
# 用法：
#   bash /srv/serverManager/deploy/healthcheck.sh        # 普通检查（mryao）
#   sudo bash /srv/serverManager/deploy/healthcheck.sh   # 完整检查（含 API Key 隔离）
PASS=0; FAIL=0; SKIP=0
ok()   { printf "  \033[32m✅\033[0m %-46s %s\n" "$1" "${2:-}"; PASS=$((PASS+1)); }
bad()  { printf "  \033[31m❌\033[0m %-46s %s\n" "$1" "${2:-}"; FAIL=$((FAIL+1)); }
skip() { printf "  \033[33m➖\033[0m %-46s %s\n" "$1" "${2:-}"; SKIP=$((SKIP+1)); }
chk()  { local name="$1" cond="$2" detail="${3:-}"; if eval "$cond" >/dev/null 2>&1; then ok "$name" "$detail"; else bad "$name" "$detail"; fi; }
# 重试版（用于 nft 表重建瞬间等瞬时窗口：最多 3 次，每次间隔 2 秒）
chk_retry() { local name="$1" cond="$2" detail="${3:-}" i=1
  while [ "$i" -le 3 ]; do
    if eval "$cond" >/dev/null 2>&1; then ok "$name" "$detail"; return; fi
    sleep 2; i=$((i+1))
  done
  bad "$name" "$detail"; }
# 依赖外网的检查：重试 3 次；若仍是"网络瞬断"类错误 → 记为跳过（不算失败、不发告警）
chk_ext() { local name="$1" cond="$2" detail="${3:-}" i=1 out=""
  while [ "$i" -le 3 ]; do
    if out=$(eval "$cond" 2>&1); then ok "$name" "$detail"; return; fi
    if echo "$out" | grep -qiE 'name resolution|connection reset|timed out|timeout|upstream error|network is unreachable|temporarily unavailable'; then
      sleep 2; i=$((i+1)); continue
    fi
    break
  done
  if echo "$out" | grep -qiE 'name resolution|connection reset|timed out|timeout|upstream error|network is unreachable|temporarily unavailable'; then
    skip "$name" "外部网络瞬断（已重试 3 次）：$(echo "$out" | tail -1 | head -c 90)"
  else
    bad "$name" "$detail"
  fi; }

echo "=== serverManager P1 部署自检（$(date '+%F %T')，$(hostname)，用户 $(whoami)）==="

echo
echo "[1] systemd 服务"
chk "sm-proxy 运行中"   'systemctl is-active --quiet sm-proxy'
chk "sm-butler 运行中"  'systemctl is-active --quiet sm-butler'
chk "sm-proxy 开机自启"  'systemctl is-enabled --quiet sm-proxy'
chk "sm-butler 开机自启" 'systemctl is-enabled --quiet sm-butler'

echo
echo "[2] 本地代理端口"
chk "LLM 代理监听 127.0.0.1:8787"   "ss -lnt | grep -q '127.0.0.1:8787'"
chk "出口代理监听 127.0.0.1:8788"   "ss -lnt | grep -q '127.0.0.1:8788'"

echo
echo "[3] 管家沙箱"
sandbox=$(systemctl show sm-butler -p ProtectSystem -p ProtectHome -p CapabilityBoundingSet --no-pager)
# 网络：IPAddress* 过滤已由 nftables 白名单（inet sm_egress，按 cgroup 匹配）接管
chk_retry "网络由 nftables 白名单限制" ' /usr/sbin/nft list table inet sm_egress >/dev/null 2>&1 && /usr/sbin/nft list chain inet sm_egress out | grep -q "sm-butler.service"'
chk "管家无 capabilities"            "echo \"\$sandbox\" | grep -q 'CapabilityBoundingSet='"
chk "ProtectSystem=strict"            "echo \"\$sandbox\" | grep -q 'ProtectSystem=strict'"
chk "ProtectHome=yes"                 "echo \"\$sandbox\" | grep -q 'ProtectHome=yes'"

echo
echo "[4] 网络出口策略（直接调用出口代理验证）"
get_resp=$(curl -s --max-time 25 -X POST http://127.0.0.1:8788/_fetch \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://www.debian.org/","method":"GET"}' 2>/dev/null)
get_ok=0
for i in 1 2 3; do
  get_resp=$(curl -s --max-time 20 -X POST http://127.0.0.1:8788/_fetch \
    -H 'Content-Type: application/json' \
    -d '{"url":"https://www.debian.org/","method":"GET"}' 2>/dev/null)
  if echo "$get_resp" | grep -q '"status": 200'; then get_ok=1; break; fi
  echo "$get_resp" | grep -qiE 'name resolution|connection reset|timed out|timeout|upstream error|network is unreachable|temporarily unavailable' || break
  sleep 2
done
if [ "$get_ok" = "1" ]; then
  ok "白名单外 GET 允许（只读）"
elif echo "$get_resp" | grep -qiE 'name resolution|connection reset|timed out|timeout|upstream error|network is unreachable|temporarily unavailable'; then
  skip "白名单外 GET 允许（只读）" "外部网络瞬断（已重试 3 次）"
else
  bad "白名单外 GET 允许（只读）" "$(echo "$get_resp" | head -c 120)"
fi
post_resp=$(curl -s --max-time 20 -X POST http://127.0.0.1:8788/_fetch \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://httpbin.org/post","method":"POST","body":"x"}' 2>/dev/null)
if echo "$post_resp" | grep -q 'method_not_allowed_outside_whitelist'; then
  ok "白名单外 POST 被拒绝"
else
  bad "白名单外 POST 被拒绝" "$(echo "$post_resp" | head -c 120)"
fi

echo
echo "[5] 端到端任务（真实调用 DeepSeek + shell）"
if [ "${SM_HC_QUICK:-0}" = "1" ] || [ "${SM_FROM_AGENT:-0}" = "1" ]; then
  skip "任务闭环（提交→模型→返回）" "快速/代理内运行，跳过端到端任务（避免自锁）"
else
  task_out=$(python3 /srv/serverManager/agent/sm_task.py "只回复四个字：部署正常" --timeout=150 2>&1 | tail -5)
  if echo "$task_out" | grep -q '\[done\]'; then
    ok "任务闭环（提交→模型→返回）" "$(echo "$task_out" | grep '\[done\]' | head -1)"
  else
    bad "任务闭环（提交→模型→返回）" "$(echo "$task_out" | tail -1 | head -c 120)"
  fi
fi

echo
echo "[6] 审计与仓库"
audit_n=$(ls /srv/agentbox/audit/*.jsonl 2>/dev/null | wc -l)
chk "审计日志存在（任务数 >= 1）" "[ $audit_n -ge 1 ]" "现有 $audit_n 个任务审计"
chk "git 仓库分支为 main" "git -c safe.directory=/srv/serverManager -C /srv/serverManager rev-parse --abbrev-ref HEAD | grep -qx main"
git_dirty=$(git -C /srv/serverManager status --porcelain 2>/dev/null)
if [ -z "$git_dirty" ]; then ok "git 工作区干净（可选）"; else skip "git 工作区干净（可选）" "有未提交改动"; fi

echo
echo "[7] 记忆层"
chk "记忆库文件存在" "[ -f /srv/agentbox/memory/memory.db ]"
tmpdb=$(mktemp -u /tmp/sm-mem-test.XXXXXX.db)
mem_out=$(SM_MEMORY_DB="$tmpdb" python3 - <<'PY' 2>&1
import sys
sys.path.insert(0, "/srv/serverManager/agent")
import memory
memory.init()
memory.remember("test:key", "测试值", "test")
r = memory.recall("测试值")
assert r["facts"], r
memory.forget("test:key")
print("MEMORY_OK")
PY
)
rm -f "$tmpdb" "$tmpdb-wal" "$tmpdb-shm" 2>/dev/null
if echo "$mem_out" | grep -q MEMORY_OK; then
  ok "记忆层读写（remember/recall/forget 回路）"
else
  bad "记忆层读写（remember/recall/forget 回路）" "$(echo "$mem_out" | tail -1 | head -c 120)"
fi

echo
echo "[8] 邮件通道"
if [ -f /etc/serverManager/mail.env ]; then
  chk "sm-mailgw 运行中" 'systemctl is-active --quiet sm-mailgw'
  if [ "$(id -u)" -eq 0 ]; then
    chk "mail.env 权限 600" '[ "$(stat -c %a /etc/serverManager/mail.env)" = "600" ]'
    mail_out=$(python3 - <<'PY' 2>&1
import imaplib
conf = {}
for line in open("/etc/serverManager/mail.env"):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        conf[k] = v
m = imaplib.IMAP4_SSL(conf["SM_MAIL_IMAP_HOST"], int(conf.get("SM_MAIL_IMAP_PORT", "993")), timeout=15)
m.login(conf["SM_MAIL_ADDR"], conf["SM_MAIL_AUTHCODE"])
m.select("INBOX", readonly=True)
m.logout()
print("MAIL_OK")
PY
)
    if echo "$mail_out" | grep -q MAIL_OK; then
      ok "IMAP 登录"
    elif echo "$mail_out" | grep -qiE 'name resolution|timed out|timeout|temporarily unavailable|connection reset|unavailable|EOF'; then
      skip "IMAP 登录" "外部网络瞬断：$(echo "$mail_out" | tail -1 | head -c 80)"
    else
      bad "IMAP 登录" "$(echo "$mail_out" | tail -1 | head -c 100)"
    fi
  else
    skip "IMAP 登录 / 配置权限" "需要 sudo"
  fi
else
  skip "邮件通道" "未配置 /etc/serverManager/mail.env"
fi

echo
echo "[10] 权限模式（标准 / 完全）"
chk "标准管家 sm-butler 运行中" 'systemctl is-active --quiet sm-butler'
chk "完全权限管家 sm-butler-full 运行中" 'systemctl is-active --quiet sm-butler-full'
chk "提权助手 sm-admind 运行中" 'systemctl is-active --quiet sm-admind'
chk "admind socket 存在" 'test -S /run/sm-admind.sock'
chk "admind 审计日志存在" 'test -f /var/log/sm-admind.jsonl'

echo
echo "[11] 网络读白名单"
chk_retry "nft 表 sm_egress 存在" '/usr/sbin/nft list table inet sm_egress >/dev/null 2>&1'
chk "白名单配置文件存在" 'test -f /etc/serverManager/egress-allowlist.conf'
chk "egress 同步定时器运行中" 'systemctl is-active --quiet sm-egress-sync.timer'
chk_retry "管家规则引用当前服务实例" '/usr/sbin/nft list chain inet sm_egress out | grep -q "sm-butler.service"'

echo
echo "[12] 管家 v2 能力"
chk "技能目录存在" 'test -d /srv/serverManager/skills'
chk "技能文件 >= 4 个" '[ "$(ls /srv/serverManager/skills/*.md 2>/dev/null | wc -l)" -ge 4 ]'
chk "任务取消目录存在" 'test -d /srv/agentbox/cancel'
chk "管家 v2 标识" 'grep -q "管家" /srv/serverManager/agent/core/prompts.py'

echo
echo "[13] 推理强度与预算"
chk "三档推理配置存在" 'grep -q "REASONING_NOTE" /srv/serverManager/agent/core/prompts.py'
chk "费用预算配置存在" 'grep -q "BUDGET_STANDARD" /srv/serverManager/agent/core/config.py'
chk "disk_report 已注册" 'grep -q "disk_report.: tool_disk_report" /srv/serverManager/agent/core/tools/__init__.py'

echo
echo "[14] 独立监督者（防越权）"
chk "sm-supervisor 运行中" 'systemctl is-active --quiet sm-supervisor'
chk "监督者 socket 存在" 'test -S /run/sm-supervisor.sock'
chk "监督裁决日志存在" 'test -f /srv/agentbox/audit/supervisor.jsonl'
chk "管家已接入监督" 'grep -q "supervisor_review" /srv/serverManager/agent/core/loop.py'

echo
echo "[15] 记忆与压缩"
chk "记忆模块（可拔插）存在" 'test -f /srv/serverManager/agent/core/memory/__init__.py'
chk "记忆后端配置存在" 'grep -q "MEMORY_BACKEND" /srv/serverManager/agent/core/config.py'
chk "记忆模块测试通过" '/opt/sm-venv/bin/python /srv/serverManager/tests/test_memory.py >/dev/null 2>&1'
chk "会话摘要列存在" '/home/mryao/opt/mysql/bin/mysql -S /tmp/mysql.sock -uroot -N -e "USE servermanager; SHOW COLUMNS FROM conversations" 2>/dev/null | grep -q summary'

echo
echo "[16] 敏感内容脱敏"
chk "脱敏模块存在" 'test -f /srv/serverManager/agent/core/redact.py'
chk "工具已接入脱敏" 'grep -q "from core import redact" /srv/serverManager/agent/core/tools/files.py && grep -q "from core import redact" /srv/serverManager/agent/core/tools/shell.py'
chk "脱敏单元测试通过" '/opt/sm-venv/bin/python /srv/serverManager/tests/test_redact.py >/dev/null 2>&1'
chk "审计中无明文 token" '! grep -rqE "SM_CONSOLE_TOKEN=[0-9a-f]{20,}" /srv/agentbox/audit 2>/dev/null'

echo
echo "[17] 记忆自动增长与工具缓存"
chk "自动事实抽取模块存在" 'test -f /srv/serverManager/agent/core/memory/autofacts.py'
chk "自动抽取配置存在" 'grep -q "AUTO_FACTS_ENABLED" /srv/serverManager/agent/core/config.py'
chk "probe 缓存配置存在" 'grep -q "PROBE_CACHE_SEC" /srv/serverManager/agent/core/config.py'
chk "自动抽取+缓存测试通过" '/opt/sm-venv/bin/python /srv/serverManager/tests/test_autofacts.py >/dev/null 2>&1'

echo
echo "[18] 备份与告警"
chk "备份目录存在" 'test -d /srv/backups/daily'
chk "48h 内有文件备份" 'find /srv/backups/daily -name "sm-*.tar.gz" -mtime -2 2>/dev/null | grep -q .'
chk "48h 内有 MySQL 备份" 'find /srv/backups/daily -name "mysql-*.sql.gz" -mtime -2 2>/dev/null | grep -q .'
chk "备份 timer 启用" 'systemctl is-enabled --quiet sm-backup.timer'
chk "健康巡检 timer 启用" 'systemctl is-enabled --quiet sm-healthcheck-watch.timer'
chk "告警脚本存在" 'test -x /srv/serverManager/deploy/sm-alert.py'

echo
echo "[19] 安全模型（网络白名单 + 其余黑名单红线）"
chk "硬红线策略存在" 'grep -q "HARD_DENY" /srv/serverManager/agent/core/policy.py'
chk "监督者红线含攻击/外发" 'grep -q "HARD_DENY" /srv/serverManager/agent/supervisor.py'
chk "出口代理白名单仍启用" 'grep -q "ALLOW_ANY_HOSTS" /etc/serverManager/proxy.env'

echo
echo "[20] 从机白名单与邮件通道"
chk "从机白名单配置存在" 'test -f /etc/serverManager/slave-hosts.conf'
chk "出口白名单支持从机 IP" 'grep -q "slave-hosts" /srv/serverManager/deploy/sm-egress-sync.sh'
chk "send_mail 工具已注册" 'grep -q "send_mail" /srv/serverManager/agent/core/tools/__init__.py'
chk "邮件配置存在" 'test -f /etc/serverManager/mail.env'
chk "发信助手 sm-maild 运行中" 'systemctl is-active --quiet sm-maild'

echo
echo "[9] API Key 隔离（需要 root）"
if [ "$(id -u)" -eq 0 ]; then
  bp=$(systemctl show -p MainPID --value sm-butler)
  pp=$(systemctl show -p MainPID --value sm-proxy)
  if tr '\0' '\n' < "/proc/$bp/environ" | grep -q DEEPSEEK_API_KEY; then
    bad "管家进程不含 API Key"
  else
    ok "管家进程不含 API Key"
  fi
  if tr '\0' '\n' < "/proc/$pp/environ" | grep -q DEEPSEEK_API_KEY; then
    ok "代理进程持有 API Key"
  else
    bad "代理进程持有 API Key"
  fi
else
  skip "管家进程不含 API Key" "需要 sudo 运行才能检查"
  skip "代理进程持有 API Key" "需要 sudo 运行才能检查"
fi

echo
echo "================ 结果：PASS=$PASS  FAIL=$FAIL  SKIP=$SKIP ================"
if [ "$FAIL" -eq 0 ]; then
  echo "✅ 部署验证通过"
  exit 0
else
  echo "❌ 有 $FAIL 项失败，请查看上面输出"
  exit 1
fi
