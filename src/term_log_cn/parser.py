"""PTY 输出解析：跳过提示符/命令回显，全屏程序直通。

通过注入 PS1/PS2 里的 OSC 标记识别提示符；遇到 alt-screen 序列时
认为进入 vim/top/htop 等全屏程序，输出直接透传不做翻译。
"""

from __future__ import annotations

from typing import Callable

from .output import OutputManager
from .width import OverlayPosition, strip_ansi

PROMPT_MARKER = b"\x01\x1b]1337;TERMLOGCN-PROMPT\x07\x02"
CONT_MARKER = b"\x01\x1b]1337;TERMLOGCN-CONT\x07\x02"
ALT_ON = b"\x1b[?1049h"
ALT_OFF = b"\x1b[?1049l"


class OutputParser:
    def __init__(
        self,
        out: OutputManager,
        on_line: Callable[[str, OverlayPosition], None],
    ):
        self.out = out
        self.on_line = on_line
        self.buf = bytearray()
        self.line_buf = bytearray()
        self.mode = "output"  # output | prompt
        self.in_alt_screen = False

    def _next_marker(self):
        candidates = []
        for marker, kind in (
            (PROMPT_MARKER, "prompt"),
            (CONT_MARKER, "prompt"),
            (ALT_ON, "alt_on"),
            (ALT_OFF, "alt_off"),
        ):
            idx = self.buf.find(marker)
            if idx >= 0:
                candidates.append((idx, kind, len(marker), marker))
        if not candidates:
            return None
        return min(candidates, key=lambda item: item[0])

    def feed(self, data: bytes) -> None:
        self.buf.extend(data)
        while True:
            found = self._next_marker()
            if not found:
                self._consume_no_marker()
                return
            idx, kind, marker_len, marker = found
            chunk = bytes(self.buf[:idx])
            del self.buf[:idx + marker_len]
            self._consume_chunk(chunk)
            if kind == "prompt":
                self._flush_partial()
                self.mode = "prompt"
            elif kind == "alt_on":
                self.in_alt_screen = True
                self.out.write_raw(marker)
            elif kind == "alt_off":
                self.in_alt_screen = False
                self.out.write_raw(marker)

    def _consume_no_marker(self) -> None:
        if not self.buf:
            return
        chunk = bytes(self.buf)
        self.buf.clear()
        self._consume_chunk(chunk)

    def _consume_chunk(self, chunk: bytes) -> None:
        if not chunk:
            return
        if self.mode == "prompt":
            if b"\n" in chunk:
                rest = chunk.split(b"\n", 1)[1]
                self.mode = "output"
                self._consume_output(rest)
            return
        if self.in_alt_screen:
            self.out.write_raw(chunk)
            return
        self._consume_output(chunk)

    def _consume_output(self, chunk: bytes) -> None:
        self.line_buf.extend(chunk)
        while b"\n" in self.line_buf:
            line, rest = bytes(self.line_buf).split(b"\n", 1)
            self.line_buf = bytearray(rest)
            self._emit_line(line + b"\n")

    def _flush_partial(self) -> None:
        if not self.line_buf:
            return
        line = bytes(self.line_buf)
        self.line_buf.clear()
        self._emit_line(line + b"\n")

    def _emit_line(self, raw: bytes) -> None:
        # 原文先原样写出，之后的所有叠加都只是临时绘制并恢复光标。
        self.out.write_raw(raw)
        plain = strip_ansi(raw)
        if not plain:
            return
        info = self.out.make_line_info(plain)
        self.on_line(plain, info)
