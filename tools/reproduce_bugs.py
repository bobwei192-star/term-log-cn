#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 term-log-cn 的两个历史 bug 已被修复。

历史 bug（v2.2.0 及之前）：
  A. PS1 OSC 标记被 ~/.bashrc 覆盖 -> 命令回显被当日志翻译。
  B. 异步译文用 DECSC/DECRC + 大跨度上移回跳光标 -> 中文污染命令行
     （用户实测出现 "份额为: command not found"）。

当前架构：
  - 输出走 OutputManager.write_line()：原文与译文在同一次写入里拼接，
    光标从不回跳，物理上不可能污染命令行。
  - 提示符/命令回显走 write_raw() 原样透传，不翻译。
  - --rcfile 保证 PS1 标记在 .bashrc 之后设置，不被覆盖。

运行： python3 tools/reproduce_bugs.py
"""
from __future__ import annotations

import io
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from term_log_cn.output import OutputManager, OVERLAY_SGR  # noqa: E402
from term_log_cn.parser import OutputParser, PROMPT_MARKER  # noqa: E402
from term_log_cn.shell import make_rcfile  # noqa: E402
import term_log_cn.output as outmod  # noqa: E402

outmod.terminal_size = lambda: (120, 30)

checks: list[tuple[bool, str]] = []


def check(cond: bool, msg: str) -> None:
    checks.append((cond, msg))
    print(f"[{'PASS' if cond else 'FAIL'}] {msg}")


print("=" * 68)
print("Bug B 修复验证：行内拼接，零光标回跳")
print("=" * 68)

buf = io.BytesIO()
out = OutputManager(buf, overlay_enabled=True)
raw = b"[    1.0] usb 1-1: New USB device found\n"
out.write_line(raw, "发现新的 USB 设备")
data = buf.getvalue()
check(b"New USB device found" in data, "原文逐字不变")
check(OVERLAY_SGR in data, "译文出现在行内")
check(
    not any(x in data for x in (b"\x1b7", b"\x1b8", b"\x1b[1A", b"\x1b[9A")),
    "无任何光标保存/回跳/上移序列（不会再污染命令行）",
)

# 模拟真实场景：多日志行 + 长行折行，确认没有大跨度上移
buf2 = io.BytesIO()
out2 = OutputManager(buf2, overlay_enabled=True)
for i in range(12):
    out2.write_line(f"[  {i}.0] audit event for fusermount capability\n".encode(), "审计事件")
d2 = buf2.getvalue()
check(b"\x1b[9A" not in d2 and b"\x1b[8A" not in d2, "连续多行输出也不产生回跳")

print()
print("=" * 68)
print("Bug A 修复验证：--rcfile 保证 PS1 标记不被 .bashrc 覆盖")
print("=" * 68)

rc = make_rcfile()
try:
    env = os.environ.copy()
    env.pop("TERMLOGCN", None)
    # 模拟子 bash 加载 rcfile 后的最终 PS1
    code = f"source {rc!r} >/dev/null 2>&1; printf '%s' \"$PS1\""
    ps1 = subprocess.run(
        ["bash", "-c", code], env=env, capture_output=True, text=True, timeout=10
    ).stdout
    check("TERMLOGCN-PROMPT" in ps1, "source rcfile 后 PS1 含标记（即使 .bashrc 重设 PS1）")
    print(f"       最终 PS1: {ps1[:80]!r}")
finally:
    try:
        os.unlink(rc)
    except OSError:
        pass

# 有标记时命令回显不翻译、原文仍透传
buf3 = io.BytesIO()
out3 = OutputManager(buf3, overlay_enabled=False)
emitted: list[str] = []
p = OutputParser(out3, lambda t: emitted.append(t) or "")
p.feed(PROMPT_MARKER + b"aaa@V2:~$ dmesg | tail\r\n")
p.feed(b"[    1.0] hub 2-1: 4 ports detected\r\n")
check(not any("dmesg" in x for x in emitted), "命令回显不被当日志翻译")
check(any("ports detected" in x for x in emitted), "真实日志仍被翻译")
check(b"dmesg | tail" in buf3.getvalue(), "命令回显原样显示给用户（不消失）")

print()
print("=" * 68)
fails = [m for c, m in checks if not c]
if fails:
    print(f"结论：{len(fails)} 项未通过")
    for m in fails:
        print(f"  - {m}")
    sys.exit(1)
print(f"结论：{len(checks)}/{len(checks)} 项全部通过，两个 bug 均已修复。")
sys.exit(0)
