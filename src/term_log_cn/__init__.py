"""term-log-cn：终端日志逐行中文直译器。

核心原则：原始日志的显示完全不变。
"""

from .cli import __version__
from .cloud import Translator
from .output import OutputManager
from .translator import LogTranslator
from .width import (
    OverlayPosition,
    compute_overlay_position,
    display_width,
    strip_ansi,
    truncate_for_terminal,
    wrap_by_columns,
)

__all__ = [
    "__version__",
    "Translator",
    "OutputManager",
    "LogTranslator",
    "OverlayPosition",
    "compute_overlay_position",
    "display_width",
    "strip_ansi",
    "truncate_for_terminal",
    "wrap_by_columns",
]
