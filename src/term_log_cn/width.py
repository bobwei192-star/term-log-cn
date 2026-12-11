"""终端显示宽度与列网格计算。

本模块是"原文零改动、译文不重叠"这一核心不变量的唯一来源。
所有定位都必须基于等宽列网格计算，禁止使用 DOM/Range 或任何
依赖实际渲染测量的方法：一行里的多个 ANSI 颜色段会让测量返回
多个矩形，从而把译文算到错误的行或直接压在原文上。
"""

from __future__ import annotations

import math
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from typing import Optional

ANSI_RE = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
OSC_RE = re.compile(rb"\x1b\][^\x07]*(?:\x07|\x1b\\)")
CTRL_RE = re.compile(rb"[\x00-\x08\x0b-\x1f\x7f]")
CTRL_STR_RE = re.compile(r"[\x00-\x1f\x7f]")


def strip_ansi(raw: bytes) -> str:
    """去掉 ANSI/OSC/控制字符，得到用于翻译的纯文本。"""
    text = ANSI_RE.sub(b"", raw)
    text = OSC_RE.sub(b"", text)
    text = CTRL_RE.sub(b"", text)
    return text.decode("utf-8", errors="replace").strip()


def char_width(ch: str) -> int:
    """单字符显示宽度：东亚全角/宽字符占 2 列，其余占 1 列。"""
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def display_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)


def terminal_size(fallback_cols: int = 100, fallback_rows: int = 24) -> tuple[int, int]:
    try:
        size = os.get_terminal_size(sys.stdout.fileno())
        return max(20, size.columns), max(5, size.lines)
    except Exception:
        return fallback_cols, fallback_rows


def truncate_for_terminal(text: str, max_width: Optional[int] = None) -> str:
    """按列宽截断，只保留放得下的部分，不加省略号。"""
    text = CTRL_STR_RE.sub(" ", str(text)).strip()
    if max_width is None:
        cols, _ = terminal_size()
        max_width = max(20, cols - 2)
    out: list[str] = []
    used = 0
    for ch in text:
        cw = char_width(ch)
        if used + cw > max_width:
            break
        out.append(ch)
        used += cw
    return "".join(out)


def wrap_by_columns(text: str, cols: int) -> list[str]:
    """按列网格把文本折成物理行；join 后必须逐字等于原文本。"""
    if cols < 1:
        raise ValueError("cols must be >= 1")
    lines: list[str] = []
    cur: list[str] = []
    used = 0
    for ch in text:
        cw = char_width(ch)
        if used + cw > cols:
            lines.append("".join(cur))
            cur = []
            used = 0
        cur.append(ch)
        used += cw
    lines.append("".join(cur))
    return lines


@dataclass(frozen=True)
class OverlayPosition:
    """译文叠加的确定性位置（1-based 列号）。

    start_col 严格大于原文最后一个物理行的占用列数，
    两者区间 [1, last_used] 与 [start_col, ...] 不相交。
    """

    row: int
    rows: int
    start_col: int
    available: int


def compute_overlay_position(
    text: str, cursor_row: int, cols: int
) -> OverlayPosition:
    """根据原文计算译文叠加位置；原文占满末行时 available=0，跳过叠加。

    参数:
        text: 已去掉 ANSI 的纯文本原文。
        cursor_row: 写完原文行之后光标所在的物理行号（0-based）。
        cols: 终端列数。

    返回:
        OverlayPosition。start_col = 末行占用列数 + 2（留 1 列间隙）。
    """
    width = display_width(text)
    if width == 0:
        return OverlayPosition(cursor_row, 1, 1, 0)

    rows = max(1, math.ceil(width / cols))
    last_used = width % cols
    if last_used == 0:
        # 最后一个物理行刚好占满；没有任何空白，绝不覆盖原文。
        return OverlayPosition(cursor_row, rows, cols + 1, 0)

    start_col = last_used + 2
    available = cols - start_col - 1
    return OverlayPosition(
        cursor_row, rows, start_col, max(0, available)
    )
