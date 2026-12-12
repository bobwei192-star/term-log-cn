"""翻译调度：本地规则优先，外部翻译器兜底。

返回译文字符串（不直接写终端）。调用方 parser 拿到译文后，与原文在
同一次 write 中拼接输出——全程无光标回跳，物理上不可能污染命令行。
"""

from __future__ import annotations

from typing import Optional

from .cloud import Translator
from .rules import generic_translate, local_translate, should_skip


class LogTranslator:
    def __init__(self, translator: Optional[Translator]):
        self.translator = translator

    def translate(self, text: str) -> str:
        """返回这一行的中文直译；无需翻译时返回空串。"""
        if should_skip(text):
            return ""
        local = local_translate(text)
        if local:
            return local
        if self.translator is not None:
            # 行内拼接要求译文在写原文时就绪，因此兜底翻译是同步的。
            # 默认无 key / --no-cloud 时 translator 为 None，零阻塞。
            try:
                return self.translator.translate_line(text) or ""
            except Exception:
                return ""
        return generic_translate(text)
