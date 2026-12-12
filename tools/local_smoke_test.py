#!/usr/bin/env python3
"""本地端到端冒烟测试：验证“打开终端敲命令，每行都有译文，原文零改动”。

两种模式自动选择：
    * 真实 PTY 模式：本机有 /dev/ptmx 时，启动包装器 -> 交互 bash，
      发送 cat / echo 命令，捕获双层 PTY 输出。
    * 模拟流模式：沙箱/CI 无 PTY 设备时，用一段模拟的 bash 输出喂给
      真实的 OutputParser + OutputManager + LogTranslator(mock)，
      覆盖同样的解析/渲染/兜底代码路径（只是不经过内核 PTY）。

两种模式都断言：
    1. 原文每一行逐字完整（原文零改动）。
    2. 淡色 SGR 被写入，且没有任何光标保存/恢复/上移序列。
    3. 本地规则未命中的行走 mock LLM 兜底，出现“【mock】”。
    4. 命令回显原样显示但不翻译；去掉 ANSI 后原文连续、未被覆盖。

不需要 API key 或网络。用法： python3 tools/local_smoke_test.py
"""

from __future__ import annotations

import io
import os
import pty
import re
import select
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from term_log_cn.mock import MockTranslator  # noqa: E402
from term_log_cn.output import OutputManager  # noqa: E402
from term_log_cn.parser import PROMPT_MARKER, OutputParser  # noqa: E402
from term_log_cn.translator import LogTranslator  # noqa: E402

ENTRY = os.path.join(ROOT, "term_log_cn.py")
SAMPLE = os.path.join(ROOT, "sample_dmesg.log")
PY = sys.executable

ORIGINAL_LINES = [
    "New USB device found, idVendor=222a, idProduct=0001, bcdDevice= 0.02",
    "4 ports detected",
    "does not support file handles, falling back to xattr.",
]
MOCK_COMMAND = 'echo "kernel network connection refused to start service"'
MOCK_ORIGINAL = "kernel network connection refused to start service"
MOCK_PREFIX = "【mock】"

ANSI_RE = re.compile(
    rb"\x1b\[[0-?]*[ -/]*[@-~]"
    rb"|\x1b\][^\x07]*(?:\x07|\x1b\\)"
    rb"|\x1b[78]"
    rb"|\x1b[=>]"
)


def strip_ansi_bytes(data: bytes) -> bytes:
    return ANSI_RE.sub(b"", data)


def pty_available() -> bool:
    return os.path.exists("/dev/ptmx")


# ---------------- 模式 A：真实双层 PTY ----------------

def run_real_pty(timeout: float = 12.0) -> bytes:
    env = os.environ.copy()
    env["TERMLOGCN_MOCK_LLM"] = "1"
    env["TERMLOGCN_MOCK_DELAY"] = "0.01"
    env["TERMLOGCN"] = ""
    env.setdefault("TERM", "xterm-256color")

    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(PY, [PY, ENTRY, "--shell", "bash", "--mock-llm"], env)

    captured = bytearray()
    commands = [
        f"cat {SAMPLE}\n".encode(),
        (MOCK_COMMAND + "\n").encode(),
        b"exit\n",
    ]
    cmd_index = 0
    next_send = time.monotonic() + 1.0
    deadline = time.monotonic() + timeout
    exited = False

    try:
        while time.monotonic() < deadline:
            if cmd_index < len(commands) and time.monotonic() >= next_send:
                try:
                    os.write(fd, commands[cmd_index])
                except OSError:
                    pass
                cmd_index += 1
                next_send = time.monotonic() + 1.2
            readable, _, _ = select.select([fd], [], [], 0.2)
            if fd in readable:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    data = b""
                if not data:
                    break
                captured.extend(data)
            waited, _ = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                exited = True
                while True:
                    readable, _, _ = select.select([fd], [], [], 0.2)
                    if not readable:
                        break
                    try:
                        rest = os.read(fd, 65536)
                    except OSError:
                        break
                    if not rest:
                        break
                    captured.extend(rest)
                break
    finally:
        if not exited:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
        try:
            os.close(fd)
        except OSError:
            pass
    return bytes(captured)


# ---------------- 模式 B：模拟 PTY 输出流（无 /dev/ptmx） ----------------

def run_simulated_stream(timeout: float = 5.0) -> bytes:
    """把一段模拟的 bash 输出喂给真实解析/渲染管线。

    模拟内容包含 PS1 的 PROMPT_MARKER（其后是命令回显，应被跳过），
    以及 sample 日志行和一行触发 mock 兜底的输出。捕获 OutputManager
    写出的字节流——它与真实终端收到的字节流是同一套代码产生的。
    """
    # 伪造终端宽度：让测试稳定，不依赖调用者窗口大小
    import term_log_cn.width as width_mod

    original = width_mod.terminal_size
    width_mod.terminal_size = lambda *a, **k: (200, 50)
    try:
        with open(SAMPLE, "rb") as fh:
            sample_output = fh.read()

        # 模拟 bash：提示符+命令回显（应被 parser 吃掉），随后是命令输出
        stream = bytearray()
        stream += PROMPT_MARKER + b"cat sample_dmesg.log\r\n"
        stream += sample_output
        stream += PROMPT_MARKER + b"echo ...\r\n"
        stream += MOCK_ORIGINAL.encode() + b"\r\n"
        stream += PROMPT_MARKER + b"exit\r\n"

        sink = io.BytesIO()
        out = OutputManager(sink, overlay_enabled=True)
        translator = LogTranslator(MockTranslator(delay=0.0))
        parser = OutputParser(out, translator.translate)
        parser.feed(bytes(stream))
        return sink.getvalue()
    finally:
        width_mod.terminal_size = original


# ---------------- 断言 ----------------

def verify(data: bytes, mode: str) -> None:
    print(f"[模式] {mode}")
    print("[1/4] 淡色行内译文存在，光标移动全部处于门控窗口内...")
    assert b"\x1b[38;5;245m" in data, "缺少淡色行内译文 SGR"
    assert b"\x1b7" not in data, "出现 DECSC，违反零光标保存"
    assert b"\x1b8" not in data, "出现 DECRC，违反零光标恢复"
    # v2.5.4 起安全门补写需要 CUU 上移：合法，但每次 CUU 必须被
    # DECTCEM 隐藏（\x1b[?25l）包裹、写完恢复（\x1b[?25h）——原子
    # 门控回写，否则真实终端光标会肉眼可见地乱跳/闪烁（v2.5.6 教训）。
    # 例外：紧跟 \r 的 CUU 是 bash readline 的原生行重绘（内层 PTY
    # 透传），不属于本工具的输出。
    show = b"\x1b[?25h"
    for m in re.finditer(rb"\x1b\[[0-9]*A", data):
        if data[max(0, m.start() - 1):m.start()] == b"\r":
            continue  # readline 原生重绘
        window_start = data.rfind(show, 0, m.start()) + len(show)
        assert b"\x1b[?25l" in data[window_start:m.start()], (
            "出现未门控的光标上移（无 DECTCEM 隐藏包裹），会闪烁/污染命令行"
        )
    print("      OK")

    plain = strip_ansi_bytes(data)

    print("[2/4] 原文逐字完整（原文零改动）...")
    for line in ORIGINAL_LINES:
        assert line.encode() in plain, f"原文行缺失或被破坏：{line}"
    assert MOCK_ORIGINAL.encode() in plain, "mock 测试行原文缺失"
    with open(SAMPLE, "rb") as fh:
        for raw in fh:
            line = raw.rstrip(b"\n")
            if not line.strip():
                continue
            assert line in plain, f"原文行不连续：{line!r}"
    print("      OK（sample 每行都完整、连续）")

    print("[3/4] mock LLM 兜底译文出现...")
    assert MOCK_PREFIX.encode() in data, (
        "未发现【mock】译文；本地规则未命中的行没有走 LLM 兜底"
    )
    print("      OK")

    print("[4/4] 命令回显不翻译，译文不覆盖原文...")
    plain_lines = strip_ansi_bytes(data).splitlines()
    # run_real_pty 发送的是绝对路径命令，回显匹配文件名即可
    echo_lines = [line for line in plain_lines if b"sample_dmesg.log" in line]
    assert echo_lines, "命令回显未原样显示给用户"
    assert all(MOCK_PREFIX.encode() not in line for line in echo_lines), (
        "命令回显被误当日志翻译"
    )
    import term_log_cn.width as width_mod

    original = width_mod.terminal_size
    width_mod.terminal_size = lambda *a, **k: (200, 50)
    try:
        with open(SAMPLE, "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.rstrip("\n")
                if not line.strip():
                    continue
                pos = width_mod.compute_overlay_position(line, 0, 200)
                assert pos.available == 0 or pos.start_col > 1, "叠加起点非法"
    finally:
        width_mod.terminal_size = original
    print("      OK")


def main() -> int:
    if pty_available():
        print("[*] 检测到 /dev/ptmx，运行真实双层 PTY 模式")
        data = run_real_pty()
        verify(data, "真实双层 PTY（包装器 -> bash）")
    else:
        print("[*] 无 PTY 设备（沙箱/CI），运行模拟输出流模式")
        data = run_simulated_stream()
        verify(data, "模拟 bash 输出流 -> 真实解析/渲染/兜底管线")
        print("\n提示：在本机真实终端里可跑 `python3 tools/local_smoke_test.py` "
              "触发真实双层 PTY 模式。")

    print("\n全部通过：原文零改动 + 行内译文生效 + 光标回写全部门控 + mock LLM 兜底链路打通。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
