"""离线 Mock LLM：用于本地验证异步兜底管线，不需要任何 API key 或网络。

实现与 ArkTranslator 相同的 Translator 协议，因此 LogTranslator / AsyncTranslator
会走完全相同的“本地规则未命中 -> 外部翻译器 -> 缓存 -> 叠加”路径。区别只在
translate_line() 返回的是确定性中文，而不是真实模型输出。

设计目的：
    1. 在没有火山方舟 key 的机器上验证“每一行都有译文”的完整链路。
    2. 验证异步兜底不会阻塞原始输出（可配置 delay 模拟网络延迟）。
    3. 作为 Translator 接口的参考实现，便于接入其它模型后端。

它不是“更好的本地规则”：它故意只做很小的词典映射，输出明显带“【mock】”
前缀，方便一眼区分这行是走了 LLM 兜底，而不是本地规则。
"""

from __future__ import annotations

import re
import time
from typing import Optional

# 伪 LLM 词典：只覆盖验证用的常见词，刻意保持很小，避免看起来像本地规则。
_MOCK_TERMS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bfailed\b", re.I), "失败"),
    (re.compile(r"\bcannot\b|\bcan't\b", re.I), "无法"),
    (re.compile(r"\bpermission denied\b", re.I), "权限被拒绝"),
    (re.compile(r"\bno such file or directory\b", re.I), "没有那个文件或目录"),
    (re.compile(r"\bconnection\b", re.I), "连接"),
    (re.compile(r"\btimeout\b", re.I), "超时"),
    (re.compile(r"\brefused\b", re.I), "被拒绝"),
    (re.compile(r"\bdevice\b", re.I), "设备"),
    (re.compile(r"\bdriver\b", re.I), "驱动"),
    (re.compile(r"\bmodule\b", re.I), "模块"),
    (re.compile(r"\bmemory\b", re.I), "内存"),
    (re.compile(r"\bprocess\b", re.I), "进程"),
    (re.compile(r"\bstarted\b", re.I), "已启动"),
    (re.compile(r"\bstopped\b", re.I), "已停止"),
    (re.compile(r"\bdisabled\b", re.I), "已禁用"),
    (re.compile(r"\benabled\b", re.I), "已启用"),
    (re.compile(r"\bunable\b", re.I), "不能"),
    (re.compile(r"\binvalid\b", re.I), "无效"),
    (re.compile(r"\bunexpected\b", re.I), "意外的"),
    (re.compile(r"\bexceeded\b", re.I), "超出"),
    (re.compile(r"\binitializ", re.I), "初始化"),
    (re.compile(r"\bkernel\b", re.I), "内核"),
    (re.compile(r"\bnetwork\b", re.I), "网络"),
    (re.compile(r"\binterface\b", re.I), "接口"),
    (re.compile(r"\bconfigured\b", re.I), "已配置"),
    (re.compile(r"\bavailable\b", re.I), "可用"),
    (re.compile(r"\brequest\b", re.I), "请求"),
    (re.compile(r"\bresponse\b", re.I), "响应"),
    (re.compile(r"\bservice\b", re.I), "服务"),
    (re.compile(r"\bsystem\b", re.I), "系统"),
    (re.compile(r"\bfile\b", re.I), "文件"),
    (re.compile(r"\bdirectory\b", re.I), "目录"),
]


def mock_translate(text: str) -> str:
    """确定性伪翻译：词典替换 + 固定前缀，保留技术标识符。"""
    result = text
    changed = False
    for pattern, replacement in _MOCK_TERMS:
        new_result, count = pattern.subn(replacement, result)
        if count:
            changed = True
            result = new_result
    body = result if changed else text
    return f"【mock】{body}"


class MockTranslator:
    """符合 Translator 协议的离线翻译器。

    Args:
        delay: 每次调用的人为延迟（秒），用于验证异步路径不阻塞原始输出。
    """

    def __init__(self, delay: float = 0.0):
        self.delay = max(0.0, float(delay))
        self.calls = 0

    def translate_line(self, text: str) -> str:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        return mock_translate(text)


def mock_delay_from_env(default: float = 0.0) -> float:
    """从 TERMLOGCN_MOCK_DELAY 读取延迟配置，非法值回退到 default。"""
    raw: Optional[str] = None
    import os

    raw = os.environ.get("TERMLOGCN_MOCK_DELAY")
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(0.0, value)
