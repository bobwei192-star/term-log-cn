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
            self.out, lambda text: self.emitted.append(text) or ""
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
        # 所有字节逐字原样透传：日志行、提示符、命令回显都不会被删改。
        # 命令回显只是“不翻译”，不是“不显示”。
        expected = b"".join(
            c.replace(PROMPT_MARKER, b"").replace(CONT_MARKER, b"") for c in chunks
        )
        actual = b"".join(self.feed(c) for c in chunks)
        self.assertEqual(actual, expected)
        # 只有日志行送进翻译器，命令回显/提示符不算日志。
        self.assertEqual(
            self.emitted,
            [
                "[  1.0] usb 1-1: new device",
                "[  2.0] Manufacturer: USB 2.0 Hub",
            ],
        )

    def test_prompt_without_marker_still_skips_command_echo(self):
        # 用户实测：粘贴命令时 readline 重绘吞掉 OSC 标记，命令回显里的
        # "New USB device found" 被误当日志翻译。独立提示符行必须兜底。
        self.feed(b"aaa@V2:~$\n")
        echo = (
            b"printf '%s\\n' '[  123.456] usb 1-1: New USB device found, "
            b"idVendor=046d, idProduct=c52b, bcdDevice= 1.00'\n"
        )
        written = self.feed(echo)
        self.assertEqual(written, echo)
        self.assertEqual(self.emitted, [])

        # 切回 output 模式后，真正的日志行仍然要翻译。
        self.feed(b"[  1.0] hub 2-1: 4 ports detected\n")
        self.assertEqual(self.emitted, ["[  1.0] hub 2-1: 4 ports detected"])


if __name__ == "__main__":
    unittest.main()
