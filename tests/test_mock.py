"""Mock LLM 及其兜底管线测试。"""

from __future__ import annotations

import io
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from term_log_cn.mock import MockTranslator, mock_translate  # noqa: E402
from term_log_cn.output import OVERLAY_SGR, OutputManager  # noqa: E402
from term_log_cn.translator import LogTranslator  # noqa: E402


class TestMockTranslator(unittest.TestCase):
    def test_mock_translate_has_prefix(self):
        out = mock_translate("network connection timeout")
        self.assertTrue(out.startswith("【mock】"), out)
        self.assertIn("连接", out)
        self.assertIn("超时", out)

    def test_mock_preserves_identifiers(self):
        out = mock_translate("usb core: failed to load module xhci_hcd")
        self.assertIn("usb core", out)
        self.assertIn("xhci_hcd", out)
        self.assertIn("失败", out)

    def test_calls_counter(self):
        m = MockTranslator()
        self.assertEqual(m.calls, 0)
        m.translate_line("failed")
        m.translate_line("failed")
        self.assertEqual(m.calls, 2)

    def test_delay_is_applied(self):
        m = MockTranslator(delay=0.03)
        start = time.monotonic()
        m.translate_line("failed")
        self.assertGreaterEqual(time.monotonic() - start, 0.025)

    def test_mock_fallback_pipeline(self):
        """Mock 走 LogTranslator 兜底，译文经 write_line 行内拼接。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        mock = MockTranslator()
        tr = LogTranslator(mock)
        raw = b"network connection timeout\n"
        plain = "network connection timeout"
        translation = tr.translate(plain)
        out.write_line(raw, translation)
        data = buf.getvalue()
        self.assertEqual(mock.calls, 1)
        self.assertIn(b"network connection timeout", data)  # 原文完好
        self.assertIn(OVERLAY_SGR, data)
        self.assertIn("【mock】".encode("utf-8"), data)
        # 全程无光标回跳
        for bad in (b"\x1b7", b"\x1b8", b"\x1b[1A"):
            self.assertNotIn(bad, data)

    def test_local_rule_bypasses_mock(self):
        """本地规则命中的行不应调用 mock 兜底。"""
        mock = MockTranslator()
        tr = LogTranslator(mock)
        out = tr.translate("hub 2-1: 4 ports detected")
        self.assertIn("端口", out)
        self.assertEqual(mock.calls, 0)


if __name__ == "__main__":
    unittest.main()
