"""输出管理：原文唯一出口 + 译文行内拼接。

设计原则（用户不可妥协的红线）：
    无论如何，日志行的显示不能受影响；使用该功能前后日志显示都不得变。

实现方式：
    write_line() 是原文进入终端的唯一路径。它在【同一次写入】里先写原文、
    再在行尾空白列追加淡色译文，光标自然前进——不做任何光标保存/回跳/
    上移，因此物理上不可能污染命令行、不可能覆盖原文、不可能改变颜色。

    write_raw() 用于提示符/回显/全屏程序的直通，纯字节原样输出。

非 TTY（管道/文件）场景由 cli 传入 overlay_enabled=False，此时完全等价于
write_raw，输出字节与输入逐字一致。
"""

from __future__ import annotations

import threading

from .width import (
    OverlayPosition,
    compute_overlay_position,
    display_width,
    terminal_size,
    truncate_for_terminal,
)

OVERLAY_SGR = b"\x1b[38;5;245m"  # 淡灰白，适合暗红/深色终端，模拟半透明
RESET_SGR = b"\x1b[0m"            # 恢复默认字符属性

# 兼容旧名称：draw_overlay/DECSC/DECRC 已不再用于光标回跳，仅保留符号。
DECSC = b""  # 已废弃：不再保存光标
DECRC = b""  # 已废弃：不再恢复光标

# 旧的 LineInfo 名称保留为别名，方便从单体脚本迁移。
LineInfo = OverlayPosition


class OutputManager:
    def __init__(self, stream, overlay_enabled: bool):
        self.stream = stream
        self.overlay_enabled = overlay_enabled
        self.lock = threading.RLock()
        self.cursor_row = 0

    def _write(self, data: bytes) -> None:
        if data:
            self.stream.write(data)
            self.stream.flush()

    def write_raw(self, data: bytes) -> None:
        """纯原文输出：逐字写出，不做任何加工（提示符/回显/全屏直通）。"""
        if not data:
            return
        with self.lock:
            self._write(data)
            self.cursor_row += data.count(b"\n")

    def make_line_info(self, text: str) -> OverlayPosition:
        cols, _ = terminal_size()
        return compute_overlay_position(text, self.cursor_row, cols)

    def write_line(self, raw: bytes, translation: str = "") -> None:
        """原文逐字不变地写出；若有译文且行尾有空间，在同一行末尾淡色追加。

        关键：原文与译文在同一次 write 中输出，光标从不回跳。
        - 原文部分（含其 ANSI 颜色序列）原样保留，位置和颜色都不变。
        - 译文只占用原文最后一个物理行末尾的空白列；空间不足则完全不写译文。
        - 译文写出后用 RESET_SGR 恢复属性，避免污染后续提示符颜色。
        - overlay_enabled=False 时等价于 write_raw（管道零污染）。
        """
        if not raw:
            return
        if not self.overlay_enabled or not translation:
            self.write_raw(raw)
            return

        # 拆出换行符：译文必须插在换行符之前，才是“同一行末尾”。
        if raw.endswith(b"\r\n"):
            body, eol = raw[:-2], b"\r\n"
        elif raw.endswith(b"\n"):
            body, eol = raw[:-1], b"\n"
        elif raw.endswith(b"\r"):
            body, eol = raw[:-1], b"\r"
        else:
            body, eol = raw, b""

        # 用可见文本计算最后一个物理行的占用列（不含 ANSI 序列）。
        plain = body.decode("utf-8", errors="replace")
        visible = strip_visible(plain)
        cols, _ = terminal_size()
        width = display_width(visible)

        overlay = b""
        if width > 0:
            last_used = width % cols
            if last_used == 0:
                last_used = cols  # 末行刚好占满，无空白
            start_col = last_used + 2          # 原文末尾留 1 列间隙
            available = cols - start_col       # 右侧留 1 列边距
            if available >= 2:
                rendered = truncate_for_terminal(translation, available)
                if rendered:
                    overlay = (
                        b" "
                        + OVERLAY_SGR
                        + rendered.encode("utf-8")
                        + RESET_SGR
                    )

        with self.lock:
            self._write(body + overlay + eol)
            self.cursor_row += eol.count(b"\n") or (1 if eol == b"\r" else 0)

    def draw_overlay(self, text: str, info: OverlayPosition, immediate: bool = True) -> None:
        """已废弃：不再支持光标回跳叠加（会在真实终端污染命令行）。

        保留此方法只为兼容旧调用；现在它不输出任何字节。
        请改用 write_line() 在写原文时一次性拼接译文。
        """
        return


def strip_visible(text: str) -> str:
    """去掉可见文本里的 ANSI/OSC/控制字符，用于显示宽度计算。"""
    import re

    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", text)
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return text
