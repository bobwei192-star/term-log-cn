#!/usr/bin/env python3
"""语料挖掘：从抓包文件里挖"经典固定行"候选（v2.6.0）。

用户定位：语料 = 经典、固定、不变的日志行（不是高频统计）。本工具从
TERMLOGCN 抓包文件（touch ~/.termlogcn_capture 触发，~/termlogcn_capture.in）
里提取逐行原文，找出**多次出现且逐字相同**的行——这正是不随设备/地址/
时间变化的经典行，最值得固化为语料。

用法：
    PYTHONPATH=src python3 tools/corpus_mine.py [--min-count 3] [--top 40]

输出：按出现次数排序的候选行清单 + 可直接编辑的 JSON 骨架
（补上译文后存为 ~/.termlogcn_corpus.json 即生效，用户条目优先于内置）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter

CAPTURE_DEFAULT = os.path.expanduser("~/termlogcn_capture.in")
CORPUS_DEFAULT = os.path.expanduser("~/.termlogcn_corpus.json")

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)")
_CTRL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")
_PROMPT_RE = re.compile(r"^[a-zA-Z0-9_.-]+@[a-zA-Z0-9_.-]+:\S*\$\s?|^#\s?")


def visible_lines(data: bytes) -> list[str]:
    text = data.decode("utf-8", errors="replace")
    text = _ANSI.sub("", text)
    out = []
    for line in text.splitlines():
        line = _CTRL.sub("", line).strip()
        if not line or _PROMPT_RE.match(line):
            continue
        out.append(line)
    return out


def is_candidate(line: str) -> bool:
    """像日志正文的行：中等长度、含字母空格、不含明显交互输入。"""
    if not 12 <= len(line) <= 160:
        return False
    if not re.search(r"[A-Za-z]{4}", line):
        return False
    if line.startswith(("$ ", "> ", "[sudo")):
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", default=CAPTURE_DEFAULT)
    ap.add_argument("--min-count", type=int, default=3)
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--skeleton", action="store_true", help="输出 JSON 骨架")
    args = ap.parse_args()

    if not os.path.exists(args.capture):
        print(f"抓包文件不存在: {args.capture}", file=sys.stderr)
        print("先在 term-log-cn 会话里 touch ~/.termlogcn_capture 开始抓包。", file=sys.stderr)
        return 1

    with open(args.capture, "rb") as fh:
        lines = visible_lines(fh.read())

    counts = Counter(ln for ln in lines if is_candidate(ln))
    picked = [
        (line, n)
        for line, n in counts.most_common(args.top)
        if n >= args.min_count
        # 已有内置语料的行不再列为候选
        and not _already_covered(line)
    ]

    print(f"共 {len(lines)} 行可见文本，候选 {len(picked)} 条（出现≥{args.min_count} 次且逐字相同）：\n")
    for line, n in picked:
        print(f"{n:4d}x  {line}")

    if args.skeleton and picked:
        existing: dict[str, str] = {}
        try:
            with open(CORPUS_DEFAULT, "r", encoding="utf-8") as fh:
                existing = json.load(fh)
        except Exception:
            pass
        for line, _n in picked:
            existing.setdefault(line, "")
        with open(CORPUS_DEFAULT + ".skeleton", "w", encoding="utf-8") as fh:
            json.dump(existing, fh, ensure_ascii=False, indent=2)
        print(f"\n骨架已写入 {CORPUS_DEFAULT}.skeleton —— 补上译文后重命名"
              f"为 {CORPUS_DEFAULT} 即生效。")
    return 0


def _already_covered(line: str) -> bool:
    from term_log_cn import corpus

    return bool(corpus.EXACT.get(line))


if __name__ == "__main__":
    sys.exit(main())
