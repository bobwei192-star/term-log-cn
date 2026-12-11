"""PTY 输出解析测试：跳过提示符、全屏程序直通。"""

import io
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from term_log_cn.output import OutputManager  # noqa: E402
from term_log_cn.parser import (  # noqa: E402
    ALT_ON,
    CONT_MARKER,
    PROMPT_MARKER,
    OutputParser,
)


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.buf = io.BytesIO()
        self.out = OutputManager(self.buf, overlay_enabled=False)
        self.emitted = []
        self.parser = OutputParser(
            self.out, lambda text, info: self.emitted.append(text)
        )

    def feed(self, data: bytes):
        before = self.buf.getvalue()
        self.parser.feed(data)
        return self.buf.getvalue()[len(before):]

    def test_plain_lines_emitted_with_raw_intact(self):
        data = b"line one\nline two\n"
        written = self.feed(data)
        self.assertEqual(written, data)
        self.assertEqual(self.emitted, ["line one", "line two"])

    def test_prompt_and_command_echo_skipped(self):
        # 提示符标记之后到换行之前的内容是命令回显，不应翻译
        self.feed(PROMPT_MARKER + b"dmesg | tail\n")
        self.assertEqual(self.emitted, [])

    def test_command_output_after_echo_translated(self):
        self.feed(PROMPT_MARKER + b"cat log\n")
        self.feed(b"[  1.0] hub 2-1: 4 ports detected\n")
        self.assertEqual(self.emitted, ["[  1.0] hub 2-1: 4 ports detected"])

    def test_alt_screen_passthrough(self):
        data = b"\x1b[?1049h" + b"vim screen content\r\n"
        written = self.feed(data)
        self.assertIn(b"vim screen content", written)
        self.assertEqual(self.emitted, [])

    def test_raw_bytes_are_never_modified(self):
        chunks = [
            b"[  1.0] usb 1-1: new device\n",
            PROMPT_MARKER + b"grep usb\n",
            b"[  2.0] Manufacturer: USB 2.0 Hub\n",
            CONT_MARKER + b"> \n",
        ]
        # 提示符标记及其后的命令回显是设计上跳过的（不算日志）；
        # 其余日志行的字节必须逐字原样写出。
        expected = (
            b"[  1.0] usb 1-1: new device\n"
            b"[  2.0] Manufacturer: USB 2.0 Hub\n"
        )
        actual = b"".join(self.feed(c) for c in chunks)
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
