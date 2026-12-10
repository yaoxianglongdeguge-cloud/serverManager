#!/usr/bin/env python3
"""disk_report 自测脚本：直接 import 副本 butler.py 中的 tool_disk_report 并打印 JSON 结果。

用法：python3 test_disk_report.py [top_n]
说明：只读，不修改任何文件，不使用 sudo。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT_DIR = os.path.join(HERE, "serverManager", "agent")
if not os.path.isdir(AGENT_DIR):
    AGENT_DIR = "/srv/serverManager/agent"
sys.path.insert(0, AGENT_DIR)

# 避免导入 butler 时因缺少环境变量/依赖而失败：设置最小环境
os.environ.setdefault("SM_MODE", "standard")
os.environ.setdefault("SM_ROOT", "/srv/agentbox")

import butler  # noqa: E402


def main():
    top_n = int(sys.argv[1]) if len(sys.argv) > 1 else 5

    # 1) 注册检查
    tool_names = [t["function"]["name"] for t in butler.TOOLS]
    assert "disk_report" in tool_names, "disk_report 未注册到 TOOLS"
    assert "disk_report" in butler.DISPATCH, "disk_report 未注册到 DISPATCH"
    assert butler.DISPATCH["disk_report"] is butler.tool_disk_report, "DISPATCH 映射错误"
    print("[OK] disk_report 已注册到 TOOLS 与 DISPATCH", file=sys.stderr)

    # 2) 直接调用函数
    result = butler.tool_disk_report(top_n=top_n)

    # 3) 结构校验
    assert isinstance(result, dict), "返回值必须是 dict"
    for key in ("mounts", "root_inode", "root_top_dirs", "warnings"):
        assert key in result, f"缺少字段：{key}"
    assert isinstance(result["mounts"], list) and result["mounts"], "mounts 为空"
    assert isinstance(result["root_top_dirs"], list), "root_top_dirs 必须是 list"
    assert len(result["root_top_dirs"]) <= top_n, "Top 目录数量超过 top_n"
    print("[OK] 返回结构校验通过", file=sys.stderr)

    # 4) 通过 DISPATCH 再调用一次，确认映射可用
    via_dispatch = butler.DISPATCH["disk_report"](top_n=top_n)
    assert via_dispatch["mounts"], "DISPATCH 调用失败"
    print("[OK] DISPATCH 调用通过", file=sys.stderr)

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
