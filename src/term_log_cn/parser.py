"""PTY 输出解析：跳过提示符/命令回显，全屏程序直通。

通过注入 PS1/PS2 里的 OSC 标记识别提示符；遇到 alt-screen 序列时
认为进入 vim/top/htop 等全屏程序，输出直接透传不做翻译。
"""

from __future__ import annotations

from typing import Callable

from .output import OutputManager

PROMPT_MARKER = b"\x01\x1b]1337;TERMLOGCN-PROMPT\x07\x02"
CONT_MARKER = b"\x01\x1b]1337;TERMLOGCN-CONT\x07\x02"
ALT_ON = b"\x1b[?1049h"
ALT_OFF = b"\x1b[?1049l"


class OutputParser:
    def __init__(
        self,
        out: OutputManager,
        translate: Callable[[str], str],
    ):
        self.out = out
        self.translate = translate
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
            # 提示符与命令回显：原样透传给用户看，但不翻译、不加译文。
            if b"\n" in chunk:
                head, rest = chunk.split(b"\n", 1)
                self.out.write_raw(head + b"\n")
                self.mode = "output"
                if rest:
                    self._consume_output(rest)
            else:
                self.out.write_raw(chunk)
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
        # 先同步拿到译文，再和原文在同一次写入里输出。
        # 绝不先写原文再回头叠加——那是污染命令行的根源。
        plain = strip_for_translate(raw)
        translation = ""
        if plain:
            try:
                translation = self.translate(plain)
            except Exception:
                translation = ""
        self.out.write_line(raw, translation)


def strip_for_translate(raw: bytes) -> str:
    """去掉 ANSI/OSC/控制字符，得到用于翻译的纯文本。"""
    import re

    text = raw.decode("utf-8", errors="replace")
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", text)
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return text.strip()
