"""命令行入口。"""

from __future__ import annotations

import argparse
import os
import sys

from .cloud import AsyncTranslator, load_cloud_config
from .output import OutputManager
from .shell import run_stdin_mode, run_wrapped_shell
from .translator import LogTranslator

__version__ = "2.2.0"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="term-log-cn",
        description="透明 shell 输出逐行中文直译器：原文零改动，译文末尾续写叠加。",
    )
    parser.add_argument(
        "--shell",
        default=os.environ.get("SHELL") or "bash",
        help="要包装的 shell，默认 $SHELL 或 bash",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="从标准输入逐行读取并翻译（用于管道和测试）",
    )
    parser.add_argument(
        "--no-cloud",
        action="store_true",
        help="禁用云端兜底，只用本地规则/词典",
    )
    parser.add_argument(
        "--mock-llm",
        action="store_true",
        help="使用离线 Mock 翻译器验证兜底管线，无需 API key 或网络",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"term-log-cn {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = OutputManager(
        sys.stdout.buffer,
        overlay_enabled=os.isatty(sys.stdout.fileno()),
    )
    config = load_cloud_config(args.no_cloud)
    mock_mode = args.mock_llm or os.environ.get("TERMLOGCN_MOCK_LLM", "") in {
        "1", "true", "yes", "on",
    }
    if mock_mode:
        from .mock import MockTranslator, mock_delay_from_env

        cloud = AsyncTranslator(MockTranslator(mock_delay_from_env()), out)
    else:
        cloud = AsyncTranslator.from_config(config, out) if config.enabled else None
    translator = LogTranslator(cloud, out)

    try:
        if args.stdin:
            return run_stdin_mode(translator, out)
        return run_wrapped_shell(args.shell, translator, out)
    finally:
        if cloud:
            cloud.shutdown()
