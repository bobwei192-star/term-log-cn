"""本地日志直译规则。

只做字面直译：不推测原因、不给修复建议。技术标识符保留原样。
本地规则优先于云端兜底，命中即返回，不阻塞输出。
"""

from __future__ import annotations

import re
from typing import Callable, Optional

TIMESTAMP_PREFIX_RE = re.compile(r"^(\[\s*\d+\.\d+\]\s*)")
AUDIT_KV_RE = re.compile(r'([A-Za-z_][\w-]*)=(?:"([^"]*)"|([^\s]+))')

KEY_MAP = {
    "type": "类型",
    "apparmor": "AppArmor",
    "operation": "操作",
    "class": "类别",
    "profile": "配置",
    "pid": "进程号",
    "comm": "进程名",
    "capability": "能力编号",
    "capname": "能力名称",
    "denied": "被拒绝",
    "requested": "被请求",
    "name": "名称",
    "flags": "标志",
    "device": "设备",
    "bus": "总线",
    "net": "网络",
    "user": "用户",
}

VALUE_MAP = {
    "DENIED": "拒绝",
    "ALLOWED": "允许",
    "capable": "capable",
    "setuid": "setuid",
    "dac_override": "dac_override",
    "user_mount": "user_mount",
}


def translate_audit(text: str) -> Optional[str]:
    if "audit:" not in text and "apparmor=" not in text:
        return None
    stamp = ""
    stamp_match = re.search(r"audit\((\d+(?:\.\d+)?)\):", text)
    body = text
    if stamp_match:
        stamp = stamp_match.group(1)
        body = text[stamp_match.end():]
    pairs = []
    for match in AUDIT_KV_RE.finditer(body):
        key = match.group(1)
        value = match.group(2) if match.group(2) is not None else match.group(3)
        pairs.append(f"{KEY_MAP.get(key, key)}={VALUE_MAP.get(value, value)}")
    if not pairs:
        return None
    prefix = f"审计（{stamp}）：" if stamp else "审计："
    return prefix + "，".join(pairs)


def _rule_manufacturer(m):
    return f"制造商：{m.group(1)}"


def _rule_product(m):
    return f"产品：{m.group(1)}"


def _rule_serial(m):
    return f"序列号：{m.group(1)}"


def _rule_device_strings(m):
    return (
        f"设备字符串：制造商索引={m.group(1)}，"
        f"产品索引={m.group(2)}，序列号索引={m.group(3)}"
    )


def _rule_new_usb(m):
    return (
        f"发现新的 USB 设备，厂商 ID={m.group(1)}，"
        f"产品 ID={m.group(2)}，设备版本号={m.group(3)}"
    )


def _rule_usb_disconnect(m):
    return f"USB 断开连接，设备编号 {m.group(1)}"


def _rule_hub_found(m):
    return f"USB 集线器 {m.group(1)}：发现 USB 集线器"


def _rule_ports(m):
    return f"检测到 {m.group(1)} 个端口"


def _rule_hid(m):
    kind = {"Mouse": "鼠标", "Keyboard": "键盘"}.get(m.group(3), m.group(3))
    return (
        f"输入设备 hidraw{m.group(1)}：USB HID v{m.group(2)} {kind} "
        f"[{m.group(4)}]，位于 {m.group(5)}"
    )


def _rule_workqueue(m):
    # 实际内核日志里 worker 标签可能有一个或两个 [..]，两种都要能翻。
    worker = " ".join(f"[{g}]" for g in (m.group(2), m.group(3)) if g)
    return (
        f"工作队列：{m.group(1)} {worker} "
        f"已 {m.group(5)} 次占用 CPU 超过 {m.group(4)} 微秒，"
        f"考虑切换到 {m.group(6)}"
    )


def _rule_overlayfs(m):
    return f"overlayfs：{m.group(1)} 不支持文件句柄，回退到 xattr"


def _rule_component_xattr(m):
    return f"{m.group(1)}：{m.group(2)} 不支持文件句柄，回退到 xattr"


def _rule_fatal_git(m):
    return "致命错误：不是 Git 仓库"


def _rule_permission(m):
    return "权限被拒绝"


def _rule_no_such(m):
    return "没有那个文件或目录"


RULES: list[tuple[re.Pattern[str], Callable[[re.Match[str]], str]]] = [
    (re.compile(r"^Manufacturer:\s*(.*)$", re.I), _rule_manufacturer),
    (re.compile(r"^Product:\s*(.*)$", re.I), _rule_product),
    (re.compile(r"^SerialNumber:\s*(.*)$", re.I), _rule_serial),
    (
        re.compile(
            r"new device strings:\s*Mfr=(\d+),\s*Product=(\d+),\s*SerialNumber=(\d+)",
            re.I,
        ),
        _rule_device_strings,
    ),
    (
        re.compile(
            r"New USB device found,\s*idVendor=([0-9a-fA-F]+),\s*"
            r"idProduct=([0-9a-fA-F]+),\s*bcdDevice=\s*([0-9a-fA-F.]+)",
            re.I,
        ),
        _rule_new_usb,
    ),
    (re.compile(r"USB disconnect,\s*device number\s*(\d+)", re.I), _rule_usb_disconnect),
    (re.compile(r"^hub\s+(\S+):\s*USB hub found$", re.I), _rule_hub_found),
    (re.compile(r"(\d+)\s+ports detected", re.I), _rule_ports),
    (
        re.compile(
            r"input,hidraw(\d+):\s*USB HID v([\d.]+)\s+(Mouse|Keyboard)\s+"
            r"\[([^\]]+)\]\s+on\s+(\S+)",
            re.I,
        ),
        _rule_hid,
    ),
    (
        re.compile(
            r"workqueue:\s*(.*?)\s*\[([^\]]+)\]\s*(?:\[([^\]]+)\]\s*)?"
            r"hogged CPU for >(\d+)us\s+(\d+)\s+times,\s*"
            r"consider switching to\s+(\S+)",
            re.I,
        ),
        _rule_workqueue,
    ),
    (
        re.compile(r"overlayfs:\s*(.*?)\s+does not support file handles", re.I),
        _rule_overlayfs,
    ),
    (
        re.compile(
            r"^([^:]+):\s*(.*?)\s+does not support file handles,?\s*"
            r"falling back to xattr\.?$",
            re.I,
        ),
        _rule_component_xattr,
    ),
    (re.compile(r"fatal:\s*not a git repository", re.I), _rule_fatal_git),
    (re.compile(r"Permission denied", re.I), _rule_permission),
    (re.compile(r"No such file or directory", re.I), _rule_no_such),
]

GENERIC_TERMS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bnew device strings\b", re.I), "设备字符串"),
    (re.compile(r"\bNew USB device found\b", re.I), "发现新的 USB 设备"),
    (re.compile(r"\bUSB disconnect\b", re.I), "USB 断开连接"),
    (re.compile(r"\bdevice number\b", re.I), "设备编号"),
    (re.compile(r"\bManufacturer\b", re.I), "制造商"),
    (re.compile(r"\bProduct\b", re.I), "产品"),
    (re.compile(r"\bSerialNumber\b", re.I), "序列号"),
    (re.compile(r"\bUSB hub found\b", re.I), "发现 USB 集线器"),
    (re.compile(r"\bports detected\b", re.I), "检测到端口"),
    (re.compile(r"\binput,hidraw", re.I), "输入设备 hidraw"),
    (re.compile(r"\bUSB HID\b", re.I), "USB HID"),
    (re.compile(r"\bMouse\b", re.I), "鼠标"),
    (re.compile(r"\bKeyboard\b", re.I), "键盘"),
    (re.compile(r"\bworkqueue\b", re.I), "工作队列"),
    (re.compile(r"\bhogged CPU for >", re.I), "占用 CPU 超过"),
    (re.compile(r"\btimes, consider switching to\b", re.I), "次，考虑切换到"),
    (re.compile(r"\bdoes not support file handles\b", re.I), "不支持文件句柄"),
    (re.compile(r"\bfalling back to\b", re.I), "回退到"),
    (re.compile(r"\boperation\b", re.I), "操作"),
    (re.compile(r"\bprofile\b", re.I), "配置"),
    (re.compile(r"\bclass\b", re.I), "类别"),
    (re.compile(r"\bpid\b", re.I), "进程号"),
    (re.compile(r"\bcomm\b", re.I), "进程名"),
    (re.compile(r"\bcapability\b", re.I), "能力"),
    (re.compile(r"\bcapname\b", re.I), "能力名称"),
    (re.compile(r"\bPermission denied\b", re.I), "权限被拒绝"),
    (re.compile(r"\bdenied\b", re.I), "拒绝"),
    (re.compile(r"\bflags\b", re.I), "标志"),
    (re.compile(r"\bname\b", re.I), "名称"),
    (re.compile(r"\berror\b", re.I), "错误"),
    (re.compile(r"\bwarning\b", re.I), "警告"),
    (re.compile(r"\bfailed\b", re.I), "失败"),
    (re.compile(r"\bnot supported\b", re.I), "不受支持"),
]


def local_translate(text: str) -> Optional[str]:
    prefix_match = TIMESTAMP_PREFIX_RE.match(text)
    prefix = ""
    core = text
    if prefix_match:
        prefix = prefix_match.group(1)
        core = text[prefix_match.end():]

    audit = translate_audit(core)
    if audit:
        return prefix + audit

    for pattern, renderer in RULES:
        match = pattern.search(core)
        if match:
            result = renderer(match)
            if result:
                return prefix + result
    return None


def generic_translate(text: str) -> Optional[str]:
    result = text
    changed = False
    for pattern, replacement in GENERIC_TERMS:
        new_result, count = pattern.subn(replacement, result)
        if count:
            changed = True
            result = new_result
    return result if changed and result != text else None


def should_skip(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if stripped in {"^C", "^D", "^Z", "^\\"}:
        return True
    if re.fullmatch(r"[-=_*#\s]+", stripped):
        return True
    if re.fullmatch(r"[0-9a-fA-Fx\s]+", stripped) and len(stripped) < 12:
        return True
    return False
