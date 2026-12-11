"""输出管理：原文唯一出口 + 译文临时叠加。

write_raw() 是原文进入终端的唯一路径，逐字写出、不做任何加工。
译文只通过 draw_overlay() 在右侧空白单元格用淡色临时绘制，随后
用 DECSC/DECRC (\x1b7 / \x1b8) 恢复光标和字符属性，因此不会改变
任何已显示原文的内容、颜色或位置。
"""

from __future__ import annotations

import threading

from .width import OverlayPosition, compute_overlay_position, terminal_size, truncate_for_terminal

OVERLAY_SGR = b"\x1b[38;5;245m"  # 淡灰白，适合暗红/深色终端，模拟半透明
DECSC = b"\x1b7"                 # 保存光标和字符属性
DECRC = b"\x1b8"                 # 恢复光标和字符属性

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
        """唯一负责输出原始日志的方法：逐字写出，不做任何加工。"""
        if not data:
            return
        with self.lock:
            self._write(data)
            self.cursor_row += data.count(b"\n")

    def make_line_info(self, text: str) -> OverlayPosition:
        cols, _ = terminal_size()
        return compute_overlay_position(text, self.cursor_row, cols)

    def draw_overlay(self, text: str, info: OverlayPosition, immediate: bool = True) -> None:
        """在右侧空白单元格临时绘制淡色译文，然后恢复光标和属性。"""
        if not self.overlay_enabled:
            return
        if info.available < 4:
            return

        rendered = truncate_for_terminal(text, info.available)
        if not rendered:
            return

        # 原文行已连同 \n 写出，光标停在“下一行的行首”。
        # 回到原文最后一个物理行只需上移 1 行，而不是 info.rows 行。
        # 上移 info.rows 行会跑到原文第一行，导致译文行号错位/压住原文。
        if immediate:
            up = 1
        else:
            _, term_rows = terminal_size()
            up = self.cursor_row - info.row + 1
            if up <= 0 or up > max(1, term_rows - 2):
                return  # 目标行已滚出屏幕，放弃叠加

        parts = [DECSC]
        if up:
            parts.append(f"\x1b[{up}A".encode("ascii"))
        parts.append(b"\r")
        if info.start_col > 1:
            parts.append(f"\x1b[{info.start_col - 1}C".encode("ascii"))
        parts.append(OVERLAY_SGR)
        parts.append(rendered.encode("utf-8"))
        parts.append(DECRC)

        with self.lock:
            self._write(b"".join(parts))
