#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""兼容入口。

真正的实现已经迁移到 src/term_log_cn/ 包。此文件保留是为了兼容
已有的调用方式（logcn 脚本、README 里的直接调用、以及从本文件
import 内部函数的旧测试）。新代码请直接使用 term_log_cn 包。
"""

import os
import sys

_PKG_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
# 必须无条件插到最前：本文件与包同名，若脚本目录优先会导入到自身。
if sys.path and sys.path[0] == _PKG_ROOT:
    pass
else:
    sys.path.insert(0, _PKG_ROOT)

# 本文件被以模块方式 import 时，Python 会先把“自己”放进 sys.modules，
# 导致下面的 from term_log_cn import 再次命中自身而失败。移除缓存后，
# 由于 src 已在 sys.path[0]，import 会正确加载到真正的包。
sys.modules.pop("term_log_cn", None)

from term_log_cn import (  # noqa: E402
    LogTranslator,
    OutputManager,
    OverlayPosition,
    __version__,
    compute_overlay_position,
    display_width,
    strip_ansi,
    truncate_for_terminal,
    wrap_by_columns,
)
from term_log_cn.cli import main  # noqa: E402
from term_log_cn.cloud import (  # noqa: E402
    ArkTranslator,
    AsyncTranslator,
    CloudConfig,
    Translator,
    load_cloud_config,
)
from term_log_cn.parser import (  # noqa: E402
    ALT_OFF,
    ALT_ON,
    CONT_MARKER,
    PROMPT_MARKER,
    OutputParser,
)
from term_log_cn.rules import (  # noqa: E402
    generic_translate,
    local_translate,
    should_skip,
    translate_audit,
)
from term_log_cn.shell import run_stdin_mode, run_wrapped_shell  # noqa: E402

LineInfo = OverlayPosition

__all__ = [
    "__version__",
    "LogTranslator",
    "OutputManager",
    "OutputParser",
    "OverlayPosition",
    "LineInfo",
    "Translator",
    "ArkTranslator",
    "AsyncTranslator",
    "CloudConfig",
    "compute_overlay_position",
    "display_width",
    "strip_ansi",
    "truncate_for_terminal",
    "wrap_by_columns",
    "local_translate",
    "generic_translate",
    "translate_audit",
    "should_skip",
    "load_cloud_config",
    "run_stdin_mode",
    "run_wrapped_shell",
    "PROMPT_MARKER",
    "CONT_MARKER",
    "ALT_ON",
    "ALT_OFF",
    "main",
]

if __name__ == "__main__":
    sys.exit(main())
