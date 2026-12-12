"""经典固定日志语料库（v2.6.0）。

定位（2026-12-12 用户明确）：语料不是"高频日志自动沉淀"，而是**经典、
固定、不变的日志行**——内核 dmesg 里大量行文本年年逐字不变（fbcon/
rfkill/Bluetooth 协议栈版本行等），它们应当零延迟、零歧义、零 GPU 消耗
地拿到译文。含变量的行（设备号、地址、字节数）不收录，留给正则规则
与 LLM。

聚焦领域（按用户要求）：Linux 内核日志 > AMD ROCm / GPU 日志 > 推理
框架日志。ROCm 与推理框架条目**只收经过本机日志核实的行**，不凭记忆
编写；用 tools/corpus_mine.py 从抓包里挖候选、人工确认后写入
~/.termlogcn_corpus.json（用户条目优先于内置条目，语料调优入口）。

查找语义：整行精确匹配（strip 后哈希查找，O(1)），任何未命中返回空串。
"""

from __future__ import annotations

import json
import os

# ---------------------------------------------------------------------------
# 内置语料：内核经典固定行（逐行核实自真实 dmesg 输出）
# ---------------------------------------------------------------------------

EXACT: dict[str, str] = {
    # --- fbcon / console ---
    "fbcon: Deferring console take-over": "fbcon：推迟控制台接管",
    # --- rfkill ---
    "rfkill: input handler disabled": "rfkill：输入处理程序已禁用",
    "rfkill: input handler enabled": "rfkill：输入处理程序已启用",
    # --- random ---
    "random: crng init done": "random：crng 初始化完成",
    # --- Bluetooth 协议栈初始化（版本行随内核版本固定） ---
    "Bluetooth: Core ver 2.22": "蓝牙：核心版本 2.22",
    "Bluetooth: RFCOMM ver 1.11": "蓝牙：RFCOMM 版本 1.11",
    "Bluetooth: RFCOMM socket layer initialized": "蓝牙：RFCOMM 套接字层已初始化",
    "Bluetooth: RFCOMM TTY layer initialized": "蓝牙：RFCOMM TTY 层已初始化",
    "Bluetooth: BNEP socket layer initialized": "蓝牙：BNEP 套接字层已初始化",
    "Bluetooth: BNEP filters: protocol multicast": "蓝牙：BNEP 过滤器：协议多播",
    "Bluetooth: BNEP (Ethernet Emulation) ver 1.3": "蓝牙：BNEP（以太网仿真）版本 1.3",
    "Bluetooth: MGMT ver 1.23": "蓝牙：MGMT 版本 1.23",
    # --- NET 协议族注册 ---
    "NET: Registered PF_ALG protocol family": "NET：已注册 PF_ALG 协议族",
    "NET: Registered PF_QIPCRTR protocol family": "NET：已注册 PF_QIPCRTR 协议族",
    # --- 内存 / 启动经典 ---
    "BIOS-provided physical RAM map:": "BIOS 提供的物理内存映射：",
    "secureboot: Secure boot enabled": "secureboot：安全启动已启用",
    # --- usbcore 经典 ---
    "usbcore: registered new interface driver usbhid": "usbcore：已注册新接口驱动 usbhid",
    # --- 推理框架 / Python 通用经典 ---
    "Traceback (most recent call last):": "回溯（最近一次调用在最后）：",
}

# ---------------------------------------------------------------------------
# 用户语料：~/.termlogcn_corpus.json（或 TERMLOGCN_CORPUS_FILE）
# {"原文行": "译文", ...}；用户条目优先于内置条目。
# ---------------------------------------------------------------------------

USER_FILE_ENV = "TERMLOGCN_CORPUS_FILE"
USER_FILE_DEFAULT = "~/.termlogcn_corpus.json"

_user: dict[str, str] = {}


def user_corpus_path() -> str:
    return os.environ.get(USER_FILE_ENV) or os.path.expanduser(USER_FILE_DEFAULT)


def reload_user_corpus(path: str | None = None) -> None:
    """（重）加载用户语料文件；文件缺失/损坏时安全忽略，不抛异常。"""
    global _user
    _user = {}
    target = path or user_corpus_path()
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            _user = {
                str(k).strip(): str(v).strip()
                for k, v in data.items()
                if str(k).strip() and str(v).strip()
            }
    except FileNotFoundError:
        pass
    except Exception:
        pass  # 语料损坏绝不能影响翻译主路径


reload_user_corpus()


def corpus_translate(text: str) -> str:
    """整行精确查找：命中返回译文，未命中返回空串。"""
    if not text:
        return ""
    key = text.strip()
    if not key:
        return ""
    hit = _user.get(key)
    if hit:
        return hit
    return EXACT.get(key, "")


def stats() -> dict[str, int]:
    """语料规模（诊断用）。"""
    return {"builtin": len(EXACT), "user": len(_user)}
