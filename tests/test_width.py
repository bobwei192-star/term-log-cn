"""列网格与定位的单元测试：锁住"不重叠、原文完整"核心不变量。"""

import io
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from term_log_cn.output import OutputManager  # noqa: E402
from term_log_cn.width import (  # noqa: E402
    compute_overlay_position,
    display_width,
    truncate_for_terminal,
    wrap_by_columns,
)

SAMPLES = [
    "[ 7.866087] Bluetooth: RFCOMM socket layer initialized",
    "[ 8.366211] usb 5-1: New USB device found, idVendor=1a40, idProduct=0101, bcdDevice= 1.11",
    "[ 13.792064] audit: type=1400 audit(1764998546.114:259): apparmor=\"DENIED\" operation=\"capable\" profile=\"user_mount3\" pid=6432 comm=\"fusermount3\" capability=7 capname=\"setuid\"",
    "[ 26.459891] workqueue: events_unbound advisory [kworker/4:1-events] hogged CPU for >10000us 4 times, consider switching to WQ_UNBOUND",
    "x" * 250,
    "中" * 60,
]


class WidthTests(unittest.TestCase):
    def test_display_width_fullwidth(self):
        self.assertEqual(display_width("abc"), 3)
        self.assertEqual(display_width("中文"), 4)
        self.assertEqual(display_width("a中b"), 4)

    def test_wrap_join_is_verbatim(self):
        for cols in (40, 80, 100, 128):
            for text in SAMPLES:
                with self.subTest(cols=cols, text=text[:20]):
                    self.assertEqual("".join(wrap_by_columns(text, cols)), text)

    def test_wrap_respects_columns(self):
        for line in wrap_by_columns("x" * 250, 100):
            self.assertLessEqual(display_width(line), 100)

    def test_truncate_no_ellipsis(self):
        out = truncate_for_terminal("abcdefgh", 4)
        self.assertEqual(out, "abcd")
        self.assertNotIn("…", out)


class OverlayPositionTests(unittest.TestCase):
    def test_start_col_strictly_after_original(self):
        cols = 100
        for text in SAMPLES:
            with self.subTest(text=text[:20]):
                info = compute_overlay_position(text, 0, cols)
                if info.available == 0:
                    continue  # 占满末行，跳过叠加是合法的
                width = display_width(text)
                last_used = width % cols
                self.assertGreater(info.start_col, last_used)

    def test_full_last_line_skips_overlay(self):
        info = compute_overlay_position("y" * 100, 0, 100)
        self.assertEqual(info.available, 0)

    def test_available_never_negative(self):
        for text in SAMPLES:
            info = compute_overlay_position(text, 0, 100)
            self.assertGreaterEqual(info.available, 0)

    def test_no_overlap_after_truncation(self):
        cols = 100
        cn = "审计：类型=1400，AppArmor=拒绝，操作=capable，配置=user_mount3"
        for text in SAMPLES:
            with self.subTest(text=text[:20]):
                info = compute_overlay_position(text, 0, cols)
                if info.available == 0:
                    continue
                rendered = truncate_for_terminal(cn, info.available)
                self.assertLessEqual(display_width(rendered), info.available)
                self.assertGreater(info.start_col, display_width(text) % cols)


class RawOutputTests(unittest.TestCase):
    def test_write_raw_is_verbatim(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=False)
        original = b"[  1.234] usb 1-1: new device\nsecond line\n"
        out.write_raw(original)
        self.assertEqual(buf.getvalue(), original)

    def test_write_line_keeps_raw_verbatim(self):
        """原文逐字不变：原文 body 必须原样出现在输出中。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        raw = b"[  1.234] usb 1-1: new device\n"
        out.write_line(raw, "发现新设备")
        data = buf.getvalue()
        self.assertIn(b"[  1.234] usb 1-1: new device", data)
        self.assertTrue(data.endswith(b"\n"))

    def test_write_line_never_moves_cursor(self):
        """绝不出现光标保存/回跳/上移——那是污染命令行的根源。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        out.write_line(b"short line\n", "短译文")
        data = buf.getvalue()
        for bad in (b"\x1b7", b"\x1b8", b"\x1b[1A", b"\x1b[A"):
            self.assertNotIn(bad, data)
        self.assertIn(b"\x1b[38;5;245m", data)  # 淡色译文
        self.assertIn(b"\x1b[0m", data)          # 属性恢复

    def test_write_line_translation_before_eol(self):
        """译文必须插在换行符之前，才是同一行末尾。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        out.write_line(b"hub 4 ports detected\n", "检测到4个端口")
        data = buf.getvalue()
        self.assertLess(data.index(b"\x1b[38;5;245m"), data.rindex(b"\n"))

    def test_write_line_no_passthrough_when_disabled(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=False)
        out.write_line(b"raw\n", "译文")
        self.assertEqual(buf.getvalue(), b"raw\n")

    def test_full_line_skips_translation(self):
        """原文占满末行时无空白，译文完全跳过，原文不变。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        raw = b"x" * 100 + b"\n"
        out.write_line(raw, "不该出现")
        self.assertEqual(buf.getvalue(), raw)


if __name__ == "__main__":
    unittest.main()
