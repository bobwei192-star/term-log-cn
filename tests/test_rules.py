"""本地翻译规则测试。"""

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from term_log_cn.rules import (  # noqa: E402
    generic_translate,
    local_translate,
    should_skip,
    translate_audit,
)


class RulesTests(unittest.TestCase):
    def test_manufacturer(self):
        self.assertEqual(
            local_translate("Manufacturer: USB 2.0 Hub"), "制造商：USB 2.0 Hub"
        )

    def test_product(self):
        self.assertEqual(local_translate("Product: USB 2.0 Hub"), "产品：USB 2.0 Hub")

    def test_new_usb_with_timestamp(self):
        line = (
            "[  8.366211] usb 5-1: New USB device found, idVendor=1a40, "
            "idProduct=0101, bcdDevice= 1.11"
        )
        out = local_translate(line)
        self.assertTrue(out.startswith("[  8.366211] "))
        self.assertIn("发现新的 USB 设备", out)
        self.assertIn("厂商 ID=1a40", out)

    def test_hub_ports(self):
        self.assertIn("4", local_translate("hub 5-1:1.0: 4 ports detected"))

    def test_audit_denied(self):
        line = (
            'audit: type=1400 audit(1764998546.114:259): apparmor="DENIED" '
            'operation="capable" profile="user_mount3" pid=6432 '
            'comm="fusermount3" capability=7 capname="setuid"'
        )
        out = translate_audit(line)
        self.assertIsNotNone(out)
        self.assertIn("拒绝", out)
        self.assertIn("进程号=6432", out)

    def test_workqueue(self):
        line = (
            "workqueue: events_unbound advisory [kworker/4:1-events] "
            "hogged CPU for >10000us 4 times, consider switching to WQ_UNBOUND"
        )
        out = local_translate(line)
        self.assertIn("工作队列", out)
        self.assertIn("WQ_UNBOUND", out)

    def test_overlayfs(self):
        line = (
            'overlayfs: "/home/aaa/overlay/abc" does not support file handles, '
            "falling back to xattr."
        )
        out = local_translate(line)
        self.assertIn("不支持文件句柄", out)

    def test_unknown_returns_none(self):
        self.assertIsNone(local_translate("completely arbitrary text 12345"))

    def test_generic_translate(self):
        out = generic_translate("Permission denied")
        self.assertEqual(out, "权限被拒绝")

    def test_should_skip(self):
        self.assertTrue(should_skip(""))
        self.assertTrue(should_skip("^C"))
        self.assertTrue(should_skip("=========="))
        self.assertFalse(should_skip("usb 1-1: new device"))


if __name__ == "__main__":
    unittest.main()
