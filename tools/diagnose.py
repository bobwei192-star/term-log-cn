#!/usr/bin/env python3
"""term-log-cn 环境自检：在你想测试的终端里运行，逐项判断为何不生效。

用法（在你自己的机器/WSL 的项目目录里）：
    python3 tools/diagnose.py

它会检查：
    1. 当前是否已经运行在包装器内部（TERMLOGCN=1）。
    2. ~/.bashrc 里是否存在注入块。
    3. Python 版本与入口文件是否存在。
    4. 翻译规则对本机真实日志是否命中。
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

BEGIN = "# >>> term-log-cn auto-inject (managed by install.sh) >>>"

OK = "[OK]"
NO = "[!!]"


def main() -> int:
    print("=" * 60)
    print("term-log-cn 环境自检")
    print("=" * 60)

    # 1. 是否已在包装器内
    in_wrap = os.environ.get("TERMLOGCN", "") == "1"
    print(f"\n1) 当前终端是否已在包装器内 (TERMLOGCN=1): "
          f"{'是' if in_wrap else '否'}")
    if in_wrap:
        print(f"   {OK} 包装器已介入这个终端，敲 dmesg/cat 应该会出译文。")
        print("   若仍无译文，看第 4 项以及终端是否为真 TTY、右侧是否有空白列。")
    else:
        print(f"   {NO} 当前是普通 shell —— 这就是“没有翻译”的直接原因。")
        print("   要么运行 ./install.sh 后重开终端；")
        print("   要么手动启动包装器：python3 term_log_cn.py --mock-llm")

    # 2. .bashrc 注入块
    bashrc = os.path.join(os.path.expanduser("~"), ".bashrc")
    injected = False
    if os.path.isfile(bashrc):
        with open(bashrc, encoding="utf-8", errors="replace") as fh:
            injected = any(BEGIN in line for line in fh)
    print(f"\n2) ~/.bashrc 注入块: {'存在' if injected else '不存在'}")
    if injected:
        print(f"   {OK} 已安装。重开终端即生效。")
    else:
        print(f"   {NO} 未安装。在项目目录运行：./install.sh")
        print("   注意：安装脚本必须在【你要用的那台机器】上运行，")
        print("   写进的是那台机器的 ~/.bashrc。")

    off = os.path.join(os.path.expanduser("~"), ".term_log_cn_off")
    if os.path.exists(off):
        print(f"   {NO} 检测到关闭开关 {off}，删除它才会启用：rm {off}")

    # 3. Python 与入口
    print(f"\n3) 运行环境")
    print(f"   Python: {sys.version.split()[0]} (需要 >= 3.10)")
    entry = os.path.join(ROOT, "term_log_cn.py")
    print(f"   入口文件: {entry} {'存在' if os.path.isfile(entry) else '不存在'}")
    if sys.version_info < (3, 10):
        print(f"   {NO} Python 版本过低")
    if not os.path.isfile(entry):
        print(f"   {NO} 入口文件缺失，项目不完整，请重新 clone")

    # 4. 翻译规则验证
    print(f"\n4) 翻译规则自检（用几条真实内核日志）")
    try:
        from term_log_cn.rules import local_translate
    except Exception as exc:  # noqa: BLE001
        print(f"   {NO} 无法导入规则模块: {exc}")
        return 1
    samples = [
        "usb 5-1: USB disconnect, device number 4",
        "usb 5-1: New USB device found, idVendor=222a, idProduct=0001, bcdDevice= 1.11",
        "overlayfs: fs on '/x/y' does not support file handles, falling back to xattr.",
    ]
    hit = 0
    for line in samples:
        result = local_translate(line)
        if result:
            hit += 1
            print(f"   {OK} {result}")
        else:
            print(f"   {NO} 未命中: {line}")
    print(f"   规则命中 {hit}/{len(samples)}")

    print("\n" + "=" * 60)
    if in_wrap:
        print("结论：包装器已运行。若日志无译文，请把当前终端截图发来，")
        print("      并确认终端是 TTY、窗口够宽（译文只在原文末尾空白列显示）。")
    elif not injected:
        print("结论：这台机器的 ~/.bashrc 没有注入块，打开终端不会自动翻译。")
        print("      在项目目录执行 ./install.sh，然后【重新打开】终端。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
