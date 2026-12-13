#!/usr/bin/env python3
"""真实 A/B：Hy-MT3-7B (llama-server CPU, 8081) vs Qwen4-35B-A3B (Strata, 8080) 历史基线。

用上次真实会话提取的 30 行 dmesg 行，同一提示词走两个端点，输出并排对比 +
延迟统计。基线 Qwen4 译文来自 ~/.termlogcn_debug.log 的 GLOSS_READY（真实会话）。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

HY_MT3_URL = "http://127.0.0.1:8081/v1/chat/completions"
QWEN4_URL = "http://127.0.0.1:8080/v1/chat/completions"

# 与 term_log_cn/cloud.py 的 SYSTEM_PROMPT 同源
SYSTEM_PROMPT = (
    "你是终端日志翻译器。把用户给的英文技术日志行翻译成简体中文，"
    "只输出译文本身，不要解释、不要前缀、不要思考过程，保持单行。"
    "保留时间戳、数字、十六进制地址、路径、标识符原样。"
)

def chat(url: str, model: str, text: str, timeout: float = 120.0) -> tuple[str, float]:
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "temperature": 0,
        "max_tokens": 512,
        "stream": False,
    }).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    dt = time.time() - t0
    content = data["choices"][0]["message"]["content"] or ""
    return content.strip(), dt


def main() -> int:
    testset = json.loads(Path(__file__).with_name("ab_testset.json").read_text())
    # 去重（同一行不同时间戳出现多次）
    uniq: dict[str, dict] = {}
    for p in testset:
        uniq.setdefault(p["src"], p)
    items = list(uniq.values())
    print(f"测试行数: {len(items)}")

    which = sys.argv[1] if len(sys.argv) > 1 else "hy"
    if which == "hy":
        url, model = HY_MT3_URL, "hy-mt3-7b"
    elif which == "qwen":
        url, model = QWEN4_URL, "qwen4-35b-a3b-ud-q4_k_xl"
    else:
        raise SystemExit("用法: ab_compare.py [hy|qwen]")

    rows = []
    for i, p in enumerate(items):
        src = p["src"]
        try:
            gloss, dt = chat(url, model, src)
        except Exception as e:
            gloss, dt = f"<ERROR: {e}>", 0.0
        rows.append({"src": src, "qwen4_baseline": p.get("qwen4", ""),
                     "new": gloss, "secs": round(dt, 2)})
        print(f"[{i+1}/{len(items)}] {dt:.2f}s {gloss[:60]}")
        sys.stdout.flush()

    out = Path(__file__).with_name(f"ab_result_{which}.json")
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    lat = [r["secs"] for r in rows if r["secs"] > 0]
    print(f"\n完成 {len(rows)} 行，平均 {sum(lat)/len(lat):.2f}s/行"
          f" 最快 {min(lat):.2f}s 最慢 {max(lat):.2f}s -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
