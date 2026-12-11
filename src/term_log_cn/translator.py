"""翻译调度：本地规则优先，外部翻译器兜底。"""

from __future__ import annotations

from typing import Optional

from .cloud import AsyncTranslator
from .output import OutputManager
from .rules import generic_translate, local_translate, should_skip
from .width import OverlayPosition


class LogTranslator:
    def __init__(
        self, cloud: Optional[AsyncTranslator], out: OutputManager
    ):
        self.cloud = cloud
        self.out = out

    def translate(self, text: str, info: OverlayPosition) -> None:
        if should_skip(text):
            return
        local = local_translate(text)
        if local:
            self.out.draw_overlay(local, info, immediate=True)
            return
        if self.cloud is not None:
            self.cloud.submit(text, info)
            return
        generic = generic_translate(text)
        if generic:
            self.out.draw_overlay(generic, info, immediate=True)
