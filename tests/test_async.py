"""异步译文与部分行刷新测试（target.md 铁律一/二的回归防线）。

用 MiniTerm 模拟真实终端的渲染（\r、CUU/CUD/CHA、SGR），验证：
  1) 原文立即、逐字出现（铁律一）；
  2) 异步译文最终渲染在同一行行尾、不重叠、不新增行（铁律二）；
  3) 安全门被破坏时拒绝补写，绝不污染。
"""

import io
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from term_log_cn.mock import MockTranslator  # noqa: E402
from term_log_cn.output import OutputManager  # noqa: E402
from term_log_cn.parser import PROMPT_MARKER, OutputParser  # noqa: E402
from term_log_cn.translator import LogTranslator  # noqa: E402

COLS = 80  # 沙箱无 TTY 时 width.terminal_size 的回退列宽


class MiniTerm:
    """极简终端模拟器：只实现本工具会用到的序列，按行列渲染。"""

    def __init__(self, cols: int = COLS):
        self.cols = cols
        self.rows: list[str] = []
        self.r = 0
        self.c = 0
        self._ensure_row()

    def _ensure_row(self):
        while self.r >= len(self.rows):
            self.rows.append("")

    def feed(self, data: bytes):
        text = data.decode("utf-8", errors="replace")
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "\x1b":
                m = re.match(r"\x1b\[([0-9]*)([ABG])", text[i:])
                if m:
                    # 真实终端（ECMA-48/xterm/VTE）：参数 0 按默认值 1 处理。
                    raw = m.group(1)
                    n = int(raw) if raw else 1
                    if n == 0:
                        n = 1
                    if m.group(2) == "A":
                        self.r = max(0, self.r - n)
                    elif m.group(2) == "B":
                        self.r = min(len(self.rows) - 1, self.r + n)
                    else:
                        self.c = n - 1
                    i += m.end()
                    continue
                m = re.match(r"\x1b\][^\x07]*\x07", text[i:])
                if m:
                    i += m.end()
                    continue
                m = re.match(r"\x1b\[[0-9;?]*[ -/]*[@-~]", text[i:])
                if m:
                    i += m.end()
                    continue
                i += 1
                continue
            if ch == "\r":
                self.c = 0
            elif ch == "\n":
                self.r += 1
                self.c = 0
                self._ensure_row()
            else:
                self._ensure_row()
                row = self.rows[self.r]
                if self.c >= len(row):
                    row = row.ljust(self.c)
                self.rows[self.r] = row[: self.c] + ch + row[self.c + 1:]
                self.c += 1
            i += 1

    def line_with(self, text: str) -> str | None:
        for row in self.rows:
            if text in row:
                return row
        return None


class FakeLLM:
    """假 LLM：延迟返回确定性译文，模拟本地推理 1–2 秒的耗时。"""

    def __init__(self, delay: float = 0.05):
        self.delay = delay

    def translate_line(self, text: str) -> str:
        time.sleep(self.delay)
        return f"【译】{text}"


# 本地规则不会命中的行，保证走异步 LLM 兜底路径
PLAIN_LINE = b"[  1.0] zzzor blim 2-1: wibble 4 flurb detected\n"
PLAIN_TEXT = PLAIN_LINE.decode().strip()


class PartialFlushTests(unittest.TestCase):
    def test_sudo_password_prompt_shows_without_newline(self):
        """sudo Password: 不带换行，空闲后必须原样刷出（铁律一）。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        emitted = []
        parser = OutputParser(out, lambda t: emitted.append(t) or "")
        chunk = b"[sudo: authenticate] Password: "
        parser.feed(chunk)
        # 未到空闲阈值时不刷
        self.assertEqual(buf.getvalue(), b"")
        time.sleep(0.13)
        parser.tick()
        # 原样刷出，且绝不送翻译（提示符区域是保护区）
        self.assertEqual(buf.getvalue(), chunk)
        self.assertEqual(emitted, [])

    def test_partial_flush_is_raw_only(self):
        """刷出的部分行不叠加译文、不产生光标移动。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        parser = OutputParser(out, lambda t: "应该不出现")
        parser.feed(b"Password: ")
        time.sleep(0.13)
        parser.tick()
        self.assertEqual(buf.getvalue(), b"Password: ")


class AsyncGlossTests(unittest.TestCase):
    def setUp(self):
        self.buf = io.BytesIO()
        self.out = OutputManager(self.buf, overlay_enabled=True)
        self.parser = OutputParser(self.out, LogTranslator(FakeLLM(delay=0.05)))
        self.term = MiniTerm()

    def _render(self):
        self.term.feed(self.buf.getvalue())
        return self.term

    def _line_records(self):
        return [r for r in self.out._records if r.kind == "line"]

    def wait_pending(self, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if any(r.pending_gloss for r in self._line_records()):
                return True
            time.sleep(0.01)
        return False

    def wait_all_glossed(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            recs = self._line_records()
            if recs and all(r.glossed for r in recs):
                return True
            time.sleep(0.01)
        return False

    def test_raw_line_appears_before_gloss(self):
        """原文必须先于译文出现（铁律二）。"""
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        self.parser.feed(PLAIN_LINE)
        before = self.buf.getvalue()
        self.assertIn(PLAIN_LINE, before)
        self.assertNotIn("【译】".encode(), before)

    def test_gloss_appended_to_same_line(self):
        """译文异步就绪后，渲染结果=原文+同一行行尾译文，不重叠、不新增行。"""
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        self.parser.feed(PLAIN_LINE)
        self.assertIn(PLAIN_LINE, self.buf.getvalue())
        self.assertTrue(self.wait_all_glossed())
        term = self._render()
        row = term.line_with(PLAIN_TEXT)
        self.assertIsNotNone(row)
        # 原文逐字完整
        self.assertIn(PLAIN_TEXT, row)
        # 译文紧跟原文末尾（原文长度列之后），不重叠
        idx = row.index(PLAIN_TEXT) + len(PLAIN_TEXT)
        tail = row[idx:]
        self.assertIn("【译】", tail)
        self.assertTrue(tail.startswith(" "))
        # 译文没有挤占原文（原文前后一致）
        self.assertTrue(row.startswith(PLAIN_TEXT))

    def test_gloss_does_not_pollute_command_echo(self):
        """命令回显行绝不能被译文污染（`份额为:` 事故回归防线）。"""
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        self.parser.feed(PLAIN_LINE)
        self.parser.feed(PROMPT_MARKER + b"sudo dmesg\n")
        self.assertTrue(self.wait_all_glossed())
        self.parser.feed(PROMPT_MARKER + b"sudo dmesg\n")
        term = self._render()
        echo_rows = [r for r in term.rows if "sudo dmesg" in r]
        self.assertEqual(len(echo_rows), 2)
        for row in echo_rows:
            self.assertEqual(row.strip(), "sudo dmesg")
        # 译文仍然补到了日志行
        self.assertIn("【译】", term.line_with(PLAIN_TEXT))

    def test_gate_skips_when_chain_broken(self):
        """行中裸 \\r（进度条）行自己没有译文资格，但不断链（v2.7.0）。

        v2.7.0 修正：\\r 不改行号，只让本行"列"不可推算——该行无译文
        资格（gloss_ok=False），但更旧的行号完好，仍应正常补写。
        注意：行尾 \\r\\n 是 PTY ONLCR 的正常产物，不算任何异常（回归
        防线：曾因把 \\r\\n 误判为断链导致真实终端异步译文永远补不上）。
        """
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        self.parser.feed(PLAIN_LINE)
        # 进度条式输出：一行里嵌着裸 \r（随换行一起发出）。
        self.parser.feed(b"progress 50%\r25%\r\n")
        self.assertTrue(self.wait_pending())
        self.parser.tick()
        time.sleep(0.05)
        self.parser.tick()
        term = self._render()
        # 进度条行：列位不可推算 → 绝不写译文（写错位置会污染重绘）
        progress_plain = term.line_with("25%")
        self.assertIsNotNone(progress_plain)
        self.assertNotIn("【译】", progress_plain)
        # 普通行：行号不受进度条影响，正常拿到译文（新契约）
        recs = self._line_records()
        self.assertFalse(recs[-1].gloss_ok, "进度条行不应有译文资格")
        self.assertFalse(recs[-1].breaks_chain, "\\r 不改行号，不应断链")
        self.assertTrue(recs[-2].glossed, "进度条之前的普通行应能补写译文")

    def test_crlf_lines_still_get_async_gloss(self):
        """PTY 正常行尾 \\r\\n 不能断链：异步译文必须能补上（真实终端回归）。"""
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        self.parser.feed(PLAIN_LINE.replace(b"\n", b"\r\n"))
        self.assertTrue(self.wait_all_glossed())
        self.parser.tick()
        term = self._render()
        self.assertIn("【译】", term.line_with(PLAIN_TEXT.rstrip("\n")))

    def test_open_sgr_line_skips_gloss(self):
        """行内 SGR 未闭合（跨行延续色）的行必须跳过译文，保护原生颜色。"""
        colored = b"\x1b[34mCode: 00 00 40 b5 db\n"  # 开蓝不关，颜色跨行延续
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        self.parser.feed(colored)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            time.sleep(0.02)
        self.parser.tick()
        raw = self.buf.getvalue()
        # 原文 SGR 原样保留
        self.assertIn(b"\x1b[34m", raw)
        # 未闭合行不写译文（无【译】、无我们自己的淡色 SGR）
        self.assertNotIn("【译】".encode(), raw)
        self.assertNotIn(b"\x1b[38;5;245m", raw)

    def test_closed_sgr_line_gets_gloss(self):
        """行内 SGR 自闭合的行照常写译文（dmesg --color=always 场景）。"""
        colored = b"\x1b[34mCode: 00 00 40 b5 db\x1b[0m\n"
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        self.parser.feed(colored)
        self.assertTrue(self.wait_all_glossed())
        self.parser.tick()
        raw = self.buf.getvalue()
        self.assertIn(b"\x1b[34m", raw)              # 原色保留
        self.assertIn(b"\x1b[38;5;245m", raw)        # 译文淡色

    def test_multi_lines_each_get_gloss_inline(self):
        """多行输出逐条补写后，每行渲染=原文+行尾译文，互不干扰。"""
        lines = [
            f"[  {i}.0] zzzor blim 2-{i}: wibble 4 flurb detected".encode() + b"\n"
            for i in range(5)
        ]
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        for line in lines:
            self.parser.feed(line)
        self.assertTrue(self.wait_all_glossed())
        self.parser.tick()
        term = self._render()
        for i in range(5):
            text = f"[  {i}.0] zzzor blim 2-{i}: wibble 4 flurb detected"
            row = term.line_with(text)
            self.assertIsNotNone(row, f"第 {i} 行缺失")
            idx = row.index(text) + len(text)
            self.assertIn("【译】", row[idx:])
        # 译文绝不产生新行：总行数 = cat log + 5 行日志
        self.assertEqual(len([r for r in term.rows if r.strip()]), 6)

    def test_overlay_off_output_untouched(self):
        """overlay 关闭（管道）时输出逐字一致。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=False)
        rec = out.write_line(b"hello\n", "译文")
        self.assertIsNone(rec)
        self.assertEqual(buf.getvalue(), b"hello\n")


class RealTerminalFlowTests(unittest.TestCase):
    """复现真实终端完整交互：提示符→命令回显→日志→新提示符。

    回归防线（2026-12-12 用户实测）：dmesg 结束后 bash 会打印新提示符
    （无换行）+ 命令回显（\\r\\n）。旧安全门把这两者当断链点，导致
    LLM 异步译文永远补不上——用户看到"没接入 LLM"。
    """

    def setUp(self):
        self.buf = io.BytesIO()
        self.out = OutputManager(self.buf, overlay_enabled=True)
        self.parser = OutputParser(self.out, LogTranslator(FakeLLM(delay=0.03)))
        self.term = MiniTerm()

    def _wait_all_glossed(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            recs = [r for r in self.out._records if r.kind == "line"]
            if recs and all(r.glossed for r in recs):
                return True
            time.sleep(0.01)
        return False

    def test_gloss_lands_after_trailing_prompt_and_echo(self):
        """dmesg 结束后的新提示符/回显不能断链：LLM 译文必须补到日志行尾。"""
        # 提示符（无换行，部分行刷出）
        self.parser.feed(PROMPT_MARKER + b"aaa@V2:~$ ")
        time.sleep(0.13)
        self.parser.tick()
        # 命令回显（真实 PTY 带硬回车 \r\n）
        self.parser.feed(b"sudo dmesg\r\n")
        # dmesg 日志：彩色闭合行 + 普通行，行尾 \r\n
        self.parser.feed(
            b"\x1b[33m[    5.590341] amdgpu 0000:c5:00.0: "
            b"detected ip block number 8 <vcn_v4_0_5>\x1b[0m\r\n"
        )
        self.parser.feed(b"[    5.605273] Bluetooth: Core ver 2.22\r\n")
        # dmesg 结束，bash 打印新提示符（无换行）——旧安全门在此断链
        self.parser.feed(PROMPT_MARKER + b"aaa@V2:~$ ")
        self.assertTrue(self._wait_all_glossed(), "存在未补写的译文记录")
        self.parser.tick()
        self.term.feed(self.buf.getvalue())
        row = self.term.line_with("Bluetooth: Core ver 2.22")
        self.assertIsNotNone(row)
        self.assertIn("【译】", row)
        row2 = self.term.line_with("detected ip block number 8")
        self.assertIsNotNone(row2)
        self.assertIn("【译】", row2)
        # 提示符行绝不能被译文污染
        for r in self.term.rows:
            if r.strip().endswith("$"):
                self.assertNotIn("【译】", r)
        # 译文不新增行
        self.assertEqual(len([r for r in self.term.rows if r.strip()]), 4)

    def test_cursor_restored_after_flush_with_partial_prompt(self):
        """光标停在提示符行中列时补写译文，恢复后提示符行逐字不变。"""
        self.parser.feed(PROMPT_MARKER + b"aaa@V2:~$ ")
        time.sleep(0.13)
        self.parser.tick()
        self.parser.feed(b"sudo dmesg\r\n")
        self.parser.feed(PLAIN_LINE.replace(b"\n", b"\r\n"))
        self.parser.feed(PROMPT_MARKER + b"aaa@V2:~/Crow_Plan/tianshi$ ")
        self.assertTrue(self._wait_all_glossed())
        time.sleep(0.13)
        self.parser.tick()
        self.term.feed(self.buf.getvalue())
        # 最后一个提示符行：内容逐字保留，无译文、无错位字符
        prompt_rows = [r for r in self.term.rows if r.strip().endswith("$")]
        self.assertTrue(prompt_rows)
        last = prompt_rows[-1]
        self.assertEqual(last.strip(), "aaa@V2:~/Crow_Plan/tianshi$")
        self.assertIn("【译】", self.term.line_with(PLAIN_TEXT.rstrip("\n")))


class RcfileTests(unittest.TestCase):
    """rcfile 必须保留用户 PS1 的颜色与内容（铁律一）。

    回归防线（2026-12-12 用户实测）：旧 rcfile 把 PS1 整体替换成无色的
    \\u@\\h:\\w\\$ ，用户 .bashrc 里的绿色 user@host + 蓝色路径全丢。
    """

    def _make_rcfile_in_temp_home(self):
        import os
        import tempfile

        from term_log_cn.shell import make_rcfile

        old_home = os.environ.get("HOME")
        tmp = tempfile.mkdtemp(prefix="termlogcn-home-")
        with open(os.path.join(tmp, ".bashrc"), "w", encoding="utf-8") as f:
            # 模拟 Debian 默认 .bashrc：无条件重设带颜色的 PS1
            f.write("PS1='\\[\\033[01;32m\\]\\u@\\h\\[\\033[00m\\]"
                    ":\\[\\033[01;34m\\]\\w\\[\\033[00m\\]\\$ '\n")
        os.environ["HOME"] = tmp
        try:
            path = make_rcfile()
            content = open(path, encoding="utf-8").read()
            return path, content
        finally:
            if old_home is not None:
                os.environ["HOME"] = old_home

    def test_rcfile_does_not_replace_user_ps1(self):
        """rcfile 不得硬编码 \\u@\\h 替换用户 PS1；标记改为幂等前置注入。"""
        _, content = self._make_rcfile_in_temp_home()
        self.assertNotIn(r"\\u@\\h", content)
        self.assertIn("TERMLOGCN-PROMPT", content)
        # 幂等：PS1 已含标记则不再注入；注入时引用原 $PS1
        self.assertIn('"$PS1"', content)

    def test_bash_ps1_keeps_user_colors(self):
        """真实 bash 加载 rcfile 后：PS1 同时含用户颜色码与标记。"""
        import os
        import subprocess

        path, _ = self._make_rcfile_in_temp_home()
        env = dict(os.environ)
        try:
            proc = subprocess.run(
                ["bash", "--rcfile", path, "-i", "-c", 'printf "%s" "$PS1"'],
                input=b"",
                capture_output=True,
                timeout=15,
                env=env,
            )
            ps1 = proc.stdout
            self.assertIn(b"TERMLOGCN-PROMPT", ps1, "标记未注入")
            self.assertIn(b"01;32m", ps1, "用户 PS1 绿色丢失")
            self.assertIn(b"01;34m", ps1, "用户 PS1 蓝色丢失")
        except (OSError, subprocess.SubprocessError):
            self.skipTest("沙箱无法运行交互 bash")


PASTE_ON = b"\x1b[?2004h"   # bash 5.2 bracketed paste 开启（每次显示提示符前发）
PASTE_OFF = b"\x1b[?2004l"  # 接受输入行时发出


class BracketedPasteTests(unittest.TestCase):
    """bash 5.2 bracketed paste 序列的真实终端回归。

    2026-12-12 用户实测两个 bug 都源自它：
    1) 空行：提示符标记前的 \\x1b[?2004h 残留被 _flush_partial 强加了
       \\n → 每次显示提示符前多一个空行；
    2) LLM 译文缺失：2004h/2004l 是 CSI 非 SGR 序列，被当"布局不可
       推算"断链 → 异步译文安全门拒绝补写。
    """

    def setUp(self):
        self.buf = io.BytesIO()
        self.out = OutputManager(self.buf, overlay_enabled=True)
        self.parser = OutputParser(self.out, LogTranslator(FakeLLM(delay=0.02)))
        self.term = MiniTerm()

    def _line_records(self):
        return [r for r in self.out._records if r.kind == "line"]

    def wait_all_glossed(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            recs = self._line_records()
            if recs and all(r.glossed for r in recs):
                return True
            time.sleep(0.01)
        return False

    def test_paste_on_leftover_adds_no_blank_line(self):
        """提示符前残留 \\x1b[?2004h 必须原样写出，绝不强加 \\n。"""
        self.parser.feed(PASTE_ON + PROMPT_MARKER + b"aaa@V2:~$ ")
        self.parser.feed(b"sudo dmesg\r\n")
        self.parser.feed(b"[    5.605273] Bluetooth: Core ver 2.22\r\n")
        self.parser.feed(PASTE_ON + PROMPT_MARKER + b"aaa@V2:~$ ")
        raw = self.buf.getvalue()
        self.assertNotIn(PASTE_ON + b"\n", raw, "残留 2004h 后被强加了换行")
        self.term.feed(raw)
        idx_echo = next(i for i, r in enumerate(self.term.rows) if "sudo dmesg" in r)
        idx_log = next(i for i, r in enumerate(self.term.rows) if "Bluetooth" in r)
        self.assertEqual(idx_log, idx_echo + 1, "日志行和回显之间出现了空行")

    def test_private_mode_csi_keeps_chain(self):
        """\\x1b[?2004h/l 只切换终端模式不改布局，不能断链（译文必须补上）。"""
        self.parser.feed(PROMPT_MARKER + b"cat log")
        self.parser.feed(PASTE_OFF + b"\r\n")  # Enter：先 2004l 再硬回车
        self.parser.feed(PLAIN_LINE.replace(b"\n", b"\r\n"))
        self.parser.feed(PASTE_ON)             # 下一个提示符前的残留
        self.parser.feed(PROMPT_MARKER + b"aaa@V2:~$ ")
        self.assertTrue(self.wait_all_glossed(), "2004h/l 断链导致译文永不补写")
        self.parser.tick()
        self.term.feed(self.buf.getvalue())
        self.assertIn("【译】", self.term.line_with(PLAIN_TEXT.rstrip("\n")))

    def test_parallel_workers_translate_concurrently(self):
        """多条日志行并发送译（本地模型 ~9s/行，串行会让译文等几分钟）。"""
        self.parser.feed(PROMPT_MARKER + b"cat log\n")
        for i in range(4):
            self.parser.feed(
                f"[  {i}.0] zzzor blim 2-{i}: wibble 4 flurb detected\n".encode()
            )
        t0 = time.monotonic()
        self.assertTrue(self.wait_all_glossed(timeout=10.0))
        elapsed = time.monotonic() - t0
        # 4 条 × 0.05s 串行 = 0.2s+；并发下应显著快于串行总和
        self.assertLess(elapsed, 0.18, f"译文串行处理，耗时 {elapsed:.2f}s")


class LargeDumpTests(unittest.TestCase):
    """大输出场景（数百行 dmesg）：译文必须优先覆盖用户看得见的最新行。

    回归防线（2026-12-12 用户实测）：655 行 dmesg，旧版按 FIFO 顺序翻译 +
    记录链 128 条上限驱逐，就绪的全是已滚出屏幕的行（记录被驱逐后连跳过
    日志都没有），用户看得见的底部行译文排在最后——30 分钟内屏幕上零译文。
    """

    N = 150  # >128，确保触发记录链驱逐

    def _feed_dump(self, delay: float):
        self.buf = io.BytesIO()
        self.out = OutputManager(self.buf, overlay_enabled=True)
        self.parser = OutputParser(self.out, LogTranslator(FakeLLM(delay=delay)))
        self.parser.feed(PROMPT_MARKER + b"aaa@V2:~$ sudo dmesg\r\n")
        for i in range(self.N):
            self.parser.feed(
                f"[  {i}.0] zzzor blim 2-{i}: wibble 4 flurb detected\r\n".encode()
            )
        self.parser.feed(PROMPT_MARKER + b"aaa@V2:~$ ")

    def _overlays_written(self) -> int:
        return self.buf.getvalue().count(b"\x1b[38;5;245m")

    def test_visible_newest_lines_get_glossed_quickly(self):
        """底部（仍在屏上）的行必须最先拿到译文，而不是排在整个转储的最后。"""
        self._feed_dump(delay=0.1)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if self._overlays_written() >= 3:
                break
            time.sleep(0.02)
        self.assertGreaterEqual(
            self._overlays_written(), 3, "1.5s 内屏幕可见行没有拿到任何译文"
        )
        # 拿到译文的必须是最新（底部）的行：锚点行号 >= N-30
        recs = [
            r
            for r in self.out._records
            if r.kind == "line" and r.glossed and r.anchor_row is not None
        ]
        self.assertTrue(recs, "没有任何已补写译文的记录")
        self.assertGreaterEqual(min(r.anchor_row for r in recs), self.N - 30)

    def test_backlog_capped_and_oldest_dropped(self):
        """积压必须封顶：超出部分丢最旧的（反正已滚出屏幕），不无限堆积。"""
        self._feed_dump(delay=0.02)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.parser.stats.get("gloss_dropped", 0) > 0:
                break
            time.sleep(0.02)
        self.assertGreater(
            self.parser.stats.get("gloss_dropped", 0),
            0,
            "积压没有封顶：600 行转储会把无用的旧行全部翻译一遍",
        )


class JunkGlossTests(unittest.TestCase):
    """模型输出净化：思考泄漏 / 前缀污染绝不能写到终端上。

    回归防线（2026-12-12 用户实测排障日志）：gloss=思考过程：…、gloss=翻译结果：
    （带空行）、gloss=The user wants a line-by-line… 等垃圾直接进了终端。
    """

    class JunkLLM:
        def __init__(self, reply: str):
            self.reply = reply

        def translate_line(self, text: str) -> str:
            return self.reply

    def _gloss_written(self, reply: str) -> str:
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        parser = OutputParser(out, LogTranslator(self.JunkLLM(reply)))
        parser.feed(b"[  1.0] zzzor blim 2-1: wibble 4 flurb detected\n")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if any(r.glossed for r in out._records if r.kind == "line"):
                break
            time.sleep(0.02)
        return buf.getvalue().decode("utf-8", errors="replace")

    def test_thinking_leak_not_written(self):
        """content 里混入思考过程时，绝不能把分析文本写到终端。"""
        raw = self._gloss_written(
            "思考过程：\n1. **分析请求**：用户需要逐行直译英文技术日志。\n"
            "2. 技术标识符需要保留。\n最终译文：内核支持的处理器："
        )
        self.assertNotIn("思考过程", raw)
        self.assertNotIn("分析请求", raw)
        self.assertIn("内核支持的处理器", raw)

    def test_translation_prefix_stripped(self):
        """“翻译：xxx” 这类前缀必须剥掉（用户实测出现 gloss=翻译：amdgpu…）。"""
        raw = self._gloss_written("翻译：蓝牙：核心版本 2.22")
        self.assertNotIn("翻译：", raw)
        self.assertIn("蓝牙：核心版本 2.22", raw)

    def test_multiline_gloss_collapsed_to_one_line(self):
        """多行译文必须压成单行（“翻译结果：\n\nBIOS-e820…”事故回归）。"""
        raw = self._gloss_written("翻译结果：\n\nBIOS-e820: [间隙 0x80…]")
        self.assertNotIn("翻译结果：", raw)
        # 译文段（淡色 SGR 内部）绝不能含换行
        m = re.search(r"\x1b\[38;5;245m(.*?)\x1b\[0m", raw, re.S)
        self.assertIsNotNone(m, "译文未被写出")
        self.assertNotIn("\n", m.group(1))


class FlickerTests(unittest.TestCase):
    """补写译文时光标上移/移回会让可见光标狂跳（用户实测“鼠标闪烁”）。

    修复契约：凡是含光标移动的补写字节流，必须以 DECTCEM 隐藏光标开头、
    恢复显示结尾，且隐藏/移动/恢复在同一次 write 里原子完成；无目标时
    绝不输出隐藏/恢复序列（不做无意义的闪烁）。
    """

    def _gloss_bytes(self) -> bytes:
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        out.write_line(b"[  1.0] zzzor blim 2-1: wibble 4 flurb detected\n", "")
        out.write_line(b"[  2.0] second line padding text here\n", "")
        # 直接登记两条待补译文并触发补写
        recs = [r for r in out._records if r.kind == "line"]
        out.queue_gloss(recs[0], "中文译文一")
        out.queue_gloss(recs[1], "中文译文二")
        return buf.getvalue()

    def test_flush_wraps_cursor_moves_with_cursor_hide_show(self):
        raw = self._gloss_bytes()
        self.assertIn(b"\x1b[?25l", raw, "补写未隐藏光标（闪烁根因）")
        self.assertIn(b"\x1b[?25h", raw, "补写后未恢复光标显示")
        # 隐藏必须在第一个光标移动（CUU/CUD/CHA）之前，恢复必须在最后
        first_move = re.search(rb"\x1b\[\d+[ABG]", raw)
        self.assertIsNotNone(first_move, "补写没有光标移动序列")
        self.assertLess(raw.index(b"\x1b[?25l"), first_move.start(),
                        "隐藏序列未在光标移动之前")
        self.assertGreater(raw.rindex(b"\x1b[?25h"), raw.rindex(b"\x1b[38;5;245m"),
                           "恢复序列必须在译文之后")

    def test_hide_show_in_same_write_as_moves(self):
        """隐藏/移动/恢复必须在同一次 write 中（原子，中途不被打断）。"""
        events: list[bytes] = []
        holder = type("Cap", (), {"write": staticmethod(lambda b: events.append(bytes(b))),
                                  "flush": staticmethod(lambda: None)})()
        out = OutputManager(holder, overlay_enabled=True)
        out.write_line(b"[  1.0] zzzor blim 2-1: wibble 4 flurb detected\n", "")
        rec = [r for r in out._records if r.kind == "line"][0]
        out.queue_gloss(rec, "中文译文")
        self.assertEqual(len(events), 2, "补写必须与原文一样是单次 write")
        raw = events[-1]
        self.assertIn(b"\x1b[?25l", raw)
        self.assertIn(b"\x1b[?25h", raw)

    def test_no_target_no_cursor_sequences(self):
        """无待补译文时 flush 不输出任何字节（包括隐藏/恢复）。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        out.write_line(b"[  1.0] zzzor blim plain line\n", "")
        self.assertEqual(out.flush_pending(), 0)
        self.assertEqual(buf.getvalue(), b"[  1.0] zzzor blim plain line\n")


class OffscreenCleanupTests(unittest.TestCase):
    """滚出屏幕的待补译文永远补不上：必须一次性放弃，停止无限重试刷日志。"""

    def test_offscreen_pending_is_abandoned_once(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        # 写满一屏以上的行，把最早的行挤出屏幕顶部
        first = out.write_line(b"[  0.0] zzzor blim very old top line\n", "")
        for i in range(60):
            out.write_line(f"[  {i + 1}.0] screen filler line number {i}\n".encode(), "")
        first.pending_gloss = "旧行译文"
        # 屏幕高度通常 24-50 行：60 行后 first 的锚点必然在屏幕上方
        out.flush_pending()
        self.assertTrue(first.abandoned, "离屏待补译文未被放弃，将无限重试")
        self.assertFalse(first.glossed, "放弃不应伪装成已补写")

    def test_abandoned_record_never_written(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        first = out.write_line(b"[  0.0] zzzor blim very old top line\n", "")
        for i in range(60):
            out.write_line(f"[  {i + 1}.0] screen filler line number {i}\n".encode(), "")
        first.pending_gloss = "旧行译文"
        before = buf.getvalue()
        out.flush_pending()
        self.assertEqual(buf.getvalue(), before, "离屏译文不应产生任何终端输出")


class HintTests(unittest.TestCase):
    """自进化知识库（v2.7.0）：行尾有余量时给出深入理解提示。

    知识条目 = {"gloss": 技术译文, "hint": 一句教学提示}；
    显示契约：提示必须与译文同行淡色追加（分隔符 ｜），放不下自动截断/
    丢弃，绝不换行、绝不覆盖原文（铁律一）。
    """

    def setUp(self):
        # 固定终端宽度 80 列：提示布局测试不依赖环境变量 COLUMNS。
        import term_log_cn.output as _out_mod

        self._orig_ts = _out_mod.terminal_size
        _out_mod.terminal_size = lambda: (80, 24)
        self.addCleanup(setattr, _out_mod, "terminal_size", self._orig_ts)

    def test_write_line_appends_hint_when_space(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        out.write_line(b"[  1.0] short line\n", "短译文", "这是教学提示")
        raw = buf.getvalue()
        self.assertIn("短译文".encode(), raw)
        self.assertIn("这是教学提示".encode(), raw)
        self.assertIn("｜".encode(), raw)
        # 全部在同一行（无新增换行）
        self.assertEqual(raw.count(b"\n"), 1)

    def test_hint_dropped_when_no_space(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        # 130 字符行（cols=80）：末物理行剩余 28 列，放不下"译文+提示"
        # 共 36 列 → 提示必须【整体丢弃】，只显示译文；绝不截断半个提示。
        long_line = ("x" * 130 + "\n").encode()
        out.write_line(long_line, "技术译文", "很长很长的教学提示放不下")
        raw = buf.getvalue()
        self.assertIn("技术译文".encode(), raw)
        self.assertNotIn("放不下".encode(), raw)
        self.assertEqual(raw.count(b"\n"), 1)

    def test_async_gloss_carries_hint(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        out.write_line(b"[  1.0] zzzor blim 2-1: wibble 4 flurb detected\n", "")
        rec = [r for r in out._records if r.kind == "line"][0]
        out.queue_gloss(rec, "异步译文", "异步教学提示")
        raw = buf.getvalue()
        self.assertIn("异步译文".encode(), raw)
        self.assertIn("异步教学提示".encode(), raw)


class KnowledgeInstantTests(unittest.TestCase):
    """知识库命中的行必须零延迟上（技术译文+提示），绝不触发 LLM。"""

    def test_instant_entry_from_knowledge(self):
        from term_log_cn.knowledge import KnowledgeStore
        from term_log_cn.translator import LogTranslator

        with tempfile.TemporaryDirectory() as tmp:
            store = KnowledgeStore(os.path.join(tmp, "k.json"))
            store.put(
                "[  3.0] wifi driver calibration finished zzzq",
                "wifi 驱动校准完成",
                "校准通常发生在链路建立后，失败会导致吞吐下降",
            )

            class Boom:
                def translate_line(self, text):  # pragma: no cover
                    raise AssertionError("知识命中不应触发 LLM")

            tr = LogTranslator(Boom(), knowledge=store)
            gloss, hint = tr.instant_entry(
                "[  3.0] wifi driver calibration finished zzzq"
            )
            self.assertEqual(gloss, "wifi 驱动校准完成")
            self.assertEqual(hint, "校准通常发生在链路建立后，失败会导致吞吐下降")

    def test_corpus_beats_knowledge(self):
        """人工核对的内置语料优先于自动学习结果。"""
        from term_log_cn.translator import LogTranslator

        class Boom:
            def translate_line(self, text):  # pragma: no cover
                raise AssertionError("语料命中不应触发 LLM")

        tr = LogTranslator(Boom())
        gloss, hint = tr.instant_entry("fbcon: Deferring console take-over")
        self.assertEqual(gloss, "fbcon：推迟控制台接管")
        self.assertEqual(hint, "")


class EvictedRecordTests(unittest.TestCase):
    """记录链驱逐后的孤儿译文：必须干净放弃，绝不回写、不无声堆积。"""

    def test_queue_gloss_on_evicted_record_is_dropped(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        rec = out.write_line(b"[  1.0] zzzor blim old line\n", "")
        # 再写 200 条记录，把 rec 驱逐出 128 条的记录链
        for i in range(200):
            out.write_line(f"[  {i}.0] fill line {i} padding\n".encode(), "")
        self.assertFalse(any(r is rec for r in out._records), "记录未被驱逐")
        before = buf.getvalue()
        out.queue_gloss(rec, "中文译文")
        self.assertEqual(buf.getvalue(), before, "孤儿记录的译文被写到了终端")
        self.assertGreaterEqual(getattr(out, "dropped_orphans", 1), 1, "孤儿丢弃未被计数")


class SelfEvolutionWiringTests(unittest.TestCase):
    """自进化机制接线（v2.7.0）：journal 记录 + 知识命中提示 + 闲时触发。

    契约：
      1) 知识库命中的行零延迟上（技术译文+提示），绝不触发 LLM；
      2) 经 LLM 翻译的行记入 journal（学习原料），命中语料/知识的不记；
      3) 终端静默且译文队列为空时，tick 把闲时标志发给 EnrichWorker。
    """

    def test_knowledge_hit_shows_gloss_and_hint_without_llm(self):
        from term_log_cn.knowledge import KnowledgeStore

        with tempfile.TemporaryDirectory() as tmp:
            store = KnowledgeStore(os.path.join(tmp, "k.json"))
            store.put(
                "[  3.0] wifi driver calibration finished zzzq",
                "wifi 驱动校准完成",
                "校准失败会导致吞吐下降",
            )

            class Boom:
                def translate_line(self, text):  # pragma: no cover
                    raise AssertionError("知识命中不应触发 LLM")

            from term_log_cn.parser import OutputParser
            from term_log_cn.translator import LogTranslator

            buf = io.BytesIO()
            out = OutputManager(buf, overlay_enabled=True)
            parser = OutputParser(
                out, LogTranslator(Boom(), knowledge=store)
            )
            parser.feed(b"[  3.0] wifi driver calibration finished zzzq\n")
            raw = buf.getvalue()
            self.assertIn("wifi 驱动校准完成".encode(), raw)
            self.assertIn("校准失败会导致吞吐下降".encode(), raw)
            parser.close()

    def test_llm_gloss_journaled_for_learning(self):
        from term_log_cn import knowledge as kn
        from term_log_cn.parser import OutputParser
        from term_log_cn.translator import LogTranslator

        with tempfile.TemporaryDirectory() as tmp:
            jpath = os.path.join(tmp, "j.jsonl")
            orig_default = kn.JOURNAL_DEFAULT
            kn.JOURNAL_DEFAULT = jpath
            try:
                class FakeLLM:
                    def translate_line(self, text):
                        return "假 LLM 译文"

                buf = io.BytesIO()
                parser = OutputParser(
                    OutputManager(buf, overlay_enabled=True),
                    LogTranslator(FakeLLM()),
                )
                parser.feed(b"[  1.0] wibble 4 flurb detected unique-line-42\n")
                parser.close()
                deadline = time.time() + 3
                entries = []
                while time.time() < deadline:
                    entries = [line for line, _g in kn.load_journal(jpath)]
                    if entries:
                        break
                    time.sleep(0.05)
                self.assertEqual(
                    len(entries), 1, "LLM 译过的行没有记入 journal"
                )
                self.assertIn("wibble 4 flurb", entries[0])
            finally:
                kn.JOURNAL_DEFAULT = orig_default

    def test_idle_tick_signals_enrich_worker(self):
        from term_log_cn import knowledge as kn
        from term_log_cn.parser import OutputParser
        from term_log_cn.translator import LogTranslator

        class FakeWorker:
            def __init__(self):
                self.states = []

            def set_idle(self, idle):
                self.states.append(idle)

        orig_idle = kn.ENRICH_IDLE_SECONDS
        kn.ENRICH_IDLE_SECONDS = 0.05
        try:
            parser = OutputParser(
                OutputManager(io.BytesIO(), overlay_enabled=True),
                LogTranslator(None),
                enrich_worker=FakeWorker(),
            )
            parser.feed(b"[  1.0] some line for idle test\n")
            time.sleep(0.15)
            parser.tick()
            self.assertIn(True, parser._enrich.states, "闲时标志未送达")
            parser.close()
        finally:
            kn.ENRICH_IDLE_SECONDS = orig_idle


class BracketedPastePrefixTests(unittest.TestCase):
    """bash 在每条命令输出前发 \\x1b[?2004l\\r（v2.7.0 回归）。

    该前缀若被粘进第一行输出的 raw，行中裸 \\r 会判断链、锚点作废，
    第一行输出的译文永远补不上（真实双层 PTY 实测【mock】count=0）。
    契约：前缀原样写出（原文逐字），但不得污染日志行记录。
    """

    def _run(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        parser = OutputParser(out, LogTranslator(MockTranslator(delay=0.0)))
        stream = bytes(
            PROMPT_MARKER
            + b'aaa@V2:~$ \r\necho hi\r\n'
            + b'\x1b[?2004l\rkernel network connection refused to start service\r\n'
            + b'\x1b[?2004h' + PROMPT_MARKER + b"aaa@V2:~$ \r\nexit\r\n"
        )
        parser.feed(stream)
        return parser, out, buf

    def test_first_output_line_translated_and_flushed(self):
        parser, out, buf = self._run()
        deadline = time.time() + 2
        while time.time() < deadline and parser.stats["gloss"] < 1:
            parser.tick()
            time.sleep(0.05)
        parser.close()
        # 第一行输出（kernel...）必须被翻译并成功补写（不是 exit 回显行）
        glossed_lines = [
            r for r in out._records
            if r.kind == "line" and r.glossed and r.plain.startswith("kernel")
        ]
        self.assertTrue(glossed_lines, "第一行输出的译文未补写（前缀断链）")
        self.assertIn("【mock】".encode(), buf.getvalue())

    def test_prefix_record_does_not_break_chain(self):
        parser, out, _buf = self._run()
        parser.close()
        kernel = [
            r for r in out._records
            if r.kind == "line" and r.plain.startswith("kernel")
        ]
        self.assertTrue(kernel, "kernel 行未生成记录")
        self.assertFalse(kernel[0].breaks_chain, "前缀粘进行记录导致断链")
        self.assertIsNotNone(kernel[0].anchor_row, "kernel 行锚点丢失")


if __name__ == "__main__":
    unittest.main()
