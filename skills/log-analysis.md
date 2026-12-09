# 日志分析

1. 范围：先问/确认时间窗与对象（服务、文件、系统日志）。
2. 采集：
   - 系统：`journalctl --since "2 hours ago" --no-pager`
   - 文件：`tail -n 200 /var/log/xxx` 或 `grep -c` 统计
3. 分类统计（先聚合再细看）：
   - 按级别：`journalctl -p err --since ...`
   - 按关键字：`grep -iE "error|fail|timeout|refused|denied" | sort | uniq -c | sort -rn | head`
4. 找模式：同一时间点多次出现、同一组件、同一错误码。
5. 输出：时间线（何时开始）、高频错误 Top3（附原文）、影响面、建议动作。
6. 注意：日志里可能有 Token/密码，回答时脱敏；不要把敏感内容写入记忆。
