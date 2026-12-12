"""命令行入口。"""

from __future__ import annotations

import argparse
import os
import sys

from .cloud import ArkTranslator, Translator, load_cloud_config
from .debug import log as dlog
from .output import OutputManager
from .shell import run_stdin_mode, run_wrapped_shell
from .translator import LogTranslator

__version__ = "2.3.1"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="term-log-cn",
        description="透明 shell 输出逐行中文直译器：原文零改动，译文行尾拼接。",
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


def build_translator(args) -> LogTranslator:
    """组装兜底翻译器：mock 优先，其次云端，都没有则为 None（纯本地、零阻塞）。"""
    config = load_cloud_config(args.no_cloud)
    mock_mode = args.mock_llm or os.environ.get("TERMLOGCN_MOCK_LLM", "") in {
        "1", "true", "yes", "on",
    }
    fallback: Translator | None = None
    if mock_mode:
        from .mock import MockTranslator, mock_delay_from_env

        fallback = MockTranslator(mock_delay_from_env())
    elif config.enabled:
        fallback = ArkTranslator(config)
    return LogTranslator(fallback)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.stdin:
        # 管道模式：只在 stdout 是真 TTY 时才叠加，保证重定向/管道零污染。
        overlay = os.isatty(sys.stdout.fileno())
    else:
        # 交互包装模式：注入块已有 [ -t 0 ] 守卫，stdin 是真 TTY 即可判定
        # 处于交互终端，强制开启译文，避免个别终端 stdout 检测失真导致零译文。
        overlay = os.isatty(sys.stdin.fileno()) or os.isatty(sys.stdout.fileno())
    out = OutputManager(sys.stdout.buffer, overlay_enabled=overlay)
    translator = build_translator(args)
    if args.stdin:
        return run_stdin_mode(translator, out)

    # 启动横幅：写到 stderr，让用户一眼确认包装器已介入。
    # 只在交互 TTY 且未显式关闭时显示；stderr 不进入日志输出流。
    if os.environ.get("TERMLOGCN_BANNER", "1").lower() not in {"0", "false", "no", "off"}:
        if os.isatty(sys.stderr.fileno()):
            fallback = type(translator.translator).__name__ if translator.translator else "local-only"
            try:
                sys.stderr.write(
                    f"[term-log-cn {__version__}] active | overlay="
                    f"{'on' if out.overlay_enabled else 'OFF'} | fallback={fallback}\n"
                )
                sys.stderr.flush()
            except Exception:
                pass
    return run_wrapped_shell(args.shell, translator, out)
