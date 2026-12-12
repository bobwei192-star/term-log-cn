"""运行时诊断日志（写文件，绝不污染终端输出）。

用途：在真实 TTY 里出问题时，能离线定位到底断在哪一环：
  启动 -> 包装器是否介入 -> overlay 是否开启 -> parser 收到多少字节
  -> emit 多少行 -> 翻译多少行 -> alt-screen 是否卡住。

默认开启，写到 ~/.termlogcn_debug.log，每次启动追加一段带时间戳的会话。
可通过 TERMLOGCN_DEBUG=0 关闭。日志量很小（节流汇总）。
"""

from __future__ import annotations

import os
import time
from typing import Any

LOG_PATH = os.path.join(os.path.expanduser("~"), ".termlogcn_debug.log")


def enabled() -> bool:
    return os.environ.get("TERMLOGCN_DEBUG", "1").strip().lower() not in {
        "0", "false", "no", "off",
    }


def log(event: str, **fields: Any) -> None:
    if not enabled():
        return
    try:
        ts = time.strftime("%H:%M:%S")
        kv = " ".join(f"{k}={v}" for k, v in fields.items())
        line = f"[{ts}] {event}" + (f" {kv}" if kv else "") + "\n"
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass  # 诊断失败绝不影响主功能
