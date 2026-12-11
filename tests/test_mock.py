"""Mock LLM 及其异步兜底管线测试。"""

from __future__ import annotations

import io
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from term_log_cn.cloud import AsyncTranslator  # noqa: E402
from term_log_cn.mock import MockTranslator, mock_translate  # noqa: E402
from term_log_cn.output import OVERLAY_SGR, DECRC, DECSC, OutputManager  # noqa: E402
from term_log_cn.width import OverlayPosition  # noqa: E402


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

    def test_async_pipeline_writes_overlay(self):
        """Mock 必须走 AsyncTranslator 的叠加路径，而不是被当成本地规则。"""
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        mock = MockTranslator()
        async_t = AsyncTranslator(mock, out)
        info = OverlayPosition(row=0, rows=1, start_col=5, available=80)
        async_t.submit("network connection timeout", info)
        # 等异步任务完成（cache/线程池）
        deadline = time.monotonic() + 2
        while buf.tell() == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        async_t.shutdown()
        data = buf.getvalue()
        self.assertEqual(mock.calls, 1)
        self.assertIn(DECSC, data)
        self.assertIn(OVERLAY_SGR, data)
        self.assertIn(DECRC, data)
        self.assertIn("【mock】".encode("utf-8"), data)

    def test_cache_avoids_second_call(self):
        buf = io.BytesIO()
        out = OutputManager(buf, overlay_enabled=True)
        mock = MockTranslator()
        async_t = AsyncTranslator(mock, out)
        info = OverlayPosition(row=0, rows=1, start_col=1, available=80)
        async_t.submit("kernel driver failed", info)
        deadline = time.monotonic() + 2
        while not async_t.cache and time.monotonic() < deadline:
            time.sleep(0.01)
        async_t.submit("kernel driver failed", info)
        time.sleep(0.05)
        async_t.shutdown()
        self.assertEqual(mock.calls, 1)


if __name__ == "__main__":
    unittest.main()
