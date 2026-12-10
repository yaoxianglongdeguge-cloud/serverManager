#!/usr/bin/env python3
"""脱敏模块测试（不包含任何真实密钥字面量；假数据运行时构造）"""
import sys

sys.path.insert(0, "/srv/serverManager/agent")

from core import redact  # noqa: E402

PASS = FAIL = 0

# 运行时构造的假凭据（避免任何真实密钥进入仓库）
FAKE_TOKEN = "ab" * 24          # 48 位 hex 形态
FAKE_SK = "sk-" + "a" * 32      # sk- 开头长串形态
FAKE_PW = "FakePass" + "9" * 12


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"[FAIL] {name} {detail}")


# 1. 敏感路径识别
for p in ("/etc/serverManager/console.env",
          "/etc/serverManager/proxy.env",
          "/etc/serverManager/tls/key.pem",
          "/etc/shadow",
          "/home/mryao/.ssh/id_ed25519",
          "/root/.ssh/authorized_keys"):
    check(f"识别敏感路径 {p}", redact.is_sensitive_path(p))
for p in ("/etc/os-release", "/srv/agentbox/work/a.txt", "/srv/serverManager/README.md"):
    check(f"非敏感路径 {p}", not redact.is_sensitive_path(p))

# 2. 文本脱敏
env_text = (f"SM_CONSOLE_TOKEN={FAKE_TOKEN}\n"
            f"DEEPSEEK_API_KEY={FAKE_SK}\n"
            f"DB_PASSWORD={FAKE_PW}\n"
            "NORMAL_VALUE=hello\n")
out, n = redact.redact_text(env_text)
check("TOKEN 被脱敏", FAKE_TOKEN not in out and "***" in out, f"替换 {n} 处")
check("API KEY 被脱敏", FAKE_SK not in out)
check("密码被脱敏", FAKE_PW not in out)
check("普通值保留", "NORMAL_VALUE=hello" in out)

# 3. Bearer / 私钥
bearer = "Authorization: Bearer " + "x" * 32
out2, _ = redact.redact_text(bearer)
check("Bearer 被脱敏", "x" * 32 not in out2)

priv = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowFAKEKEYBODY\n-----END RSA PRIVATE KEY-----"
out3, _ = redact.redact_text(priv)
check("私钥块被脱敏", "MIIEowFAKEKEYBODY" not in out3)

# 4. 敏感文件元信息
meta = redact.sensitive_meta("/etc/serverManager/console.env")
check("敏感文件只给元信息", meta.get("redacted") is True and "exists" in meta,
      f"exists={meta.get('exists')} size={meta.get('size')}")

# 5. 普通文本不受影响
o, n2 = redact.redact_text("根分区 38%，一切正常")
check("普通文本不变", o == "根分区 38%，一切正常" and n2 == 0)

print(f"\n结果: PASS={PASS} FAIL={FAIL}")
sys.exit(0 if FAIL == 0 else 1)
