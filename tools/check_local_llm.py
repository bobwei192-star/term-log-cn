#!/usr/bin/env python3
"""Probe the configured Chat Completions backend before real terminal use.

Usage:
    python3 tools/check_local_llm.py

Configuration comes from environment variables and/or ~/.termlogcn.json.
See README "Translation sources" for Gufo / Strata setup examples.
"""

from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from term_log_cn.cloud import ChatCompletionsTranslator, load_cloud_config  # noqa: E402

SAMPLE = "[  123.456] usb 1-1: New USB device found, idVendor=046d, idProduct=c52b, bcdDevice= 1.00"


def main() -> int:
    config = load_cloud_config(no_cloud=False)
    print(f"enabled : {config.enabled}")
    print(f"local   : {config.local}")
    print(f"base_url: {config.base_url}")
    print(f"model   : {config.model}")
    print(f"timeout : {config.timeout}s")
    print(f"key     : {'<set>' if config.api_key else '<none>'}")

    if not config.enabled:
        print(
            "\nERROR: fallback is disabled. Set a local base_url in "
            "~/.termlogcn.json or via TERMLOGCN_BASE_URL.",
            file=sys.stderr,
        )
        return 2

    translator = ChatCompletionsTranslator(config)
    started = time.monotonic()
    try:
        result = translator.translate_line(SAMPLE)
    except Exception as exc:  # noqa: BLE001
        print(f"\nERROR: request failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    elapsed = time.monotonic() - started

    print(f"\nlatency : {elapsed:.2f}s")
    print(f"sample  : {SAMPLE}")
    print(f"gloss   : {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
