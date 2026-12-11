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

    def test_overlay_restores_cursor(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        info = compute_overlay_position("short line", 0, 100)
        out.draw_overlay("短行", info, immediate=True)
        data = buf.getvalue()
        self.assertIn(b"\x1b7", data)   # DECSC
        self.assertIn(b"\x1b8", data)   # DECRC
        self.assertIn(b"\x1b[1A", data)  # 只上移 1 行到最后物理行

    def test_overlay_does_not_use_rows_for_cursor_up(self):
        """长行折行后，上移量必须是 1，不能是 rows。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        info = compute_overlay_position("x" * 250, 0, 100)
        out.draw_overlay("译文译文译文", info, immediate=True)
        data = buf.getvalue()
        self.assertIn(b"\x1b[1A", data)
        self.assertNotIn(b"\x1b[3A", data)


if __name__ == "__main__":
    unittest.main()
