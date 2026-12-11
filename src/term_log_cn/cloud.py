"""云端兜底翻译器。

抽象出 Translator 协议：本地规则未命中时调用外部翻译器。
默认是火山方舟兼容的 OpenAI Chat Completions 实现，异步、带缓存、
并发受限；结果到达后才叠加，绝不阻塞原始输出。
"""

from __future__ import annotations

import json
import os
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable

from .output import OutputManager
from .width import OverlayPosition

SYSTEM_PROMPT = (
    "你是技术日志逐行直译器。把用户给出的单行英文日志逐字翻译成中文。"
    "只输出中文译文，不要解释原因，不要补充修复建议，不要输出多余前缀。"
    "技术标识符保留原样，例如 usb、hidraw、AppArmor、WQ_UNBOUND、overlayfs、"
    "xattr、pid、comm、idVendor、idProduct、bcdDevice。"
    "如果原文已经是中文或无法翻译，就原样输出。"
)


@runtime_checkable
class Translator(Protocol):
    """外部翻译器接口：给定一行原文，返回中文直译。"""

    def translate_line(self, text: str) -> str: ...


@dataclass
class CloudConfig:
    enabled: bool
    api_key: str
    base_url: str
    model: str
    timeout: int = 8


def load_cloud_config(no_cloud: bool) -> CloudConfig:
    api_key = os.environ.get("TERMLOGCN_API_KEY") or os.environ.get("ARK_API_KEY", "")
    base_url = (
        os.environ.get("TERMLOGCN_BASE_URL")
        or os.environ.get("ARK_BASE_URL")
        or "https://ark.cn-beijing.volces.com/api/v3"
    ).rstrip("/")
    model = (
        os.environ.get("TERMLOGCN_MODEL")
        or os.environ.get("ARK_MODEL")
        or "doubao-seed-2-0-mini"
    )
    return CloudConfig(
        enabled=bool(api_key) and not no_cloud,
        api_key=api_key,
        base_url=base_url,
        model=model,
    )


class ArkTranslator:
    """火山方舟兼容 Chat Completions 的同步翻译器。"""

    def __init__(self, config: CloudConfig):
        self.config = config

    def translate_line(self, text: str) -> str:
        url = self.config.base_url
        if not url.endswith("/chat/completions"):
            url = url + "/chat/completions"
        body = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text[:1000]},
            ],
            "temperature": 0,
            "max_tokens": 256,
            "stream": False,
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.config.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        choices = payload.get("choices") or []
        if not choices:
            raise RuntimeError("响应中没有 choices")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        result = str(content).strip()
        if not result:
            raise RuntimeError("响应内容为空")
        return result


class AsyncTranslator:
    """把任意同步 Translator 包装成异步提交 + 缓存 + 并发受限。"""

    def __init__(self, translator: Translator, out: OutputManager, max_workers: int = 4):
        self.translator = translator
        self.out = out
        self.cache: dict[str, str] = {}
        self.cache_lock = threading.Lock()
        self.executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="termlogcn-cloud"
        )
        self._shutdown = False

    @classmethod
    def from_config(cls, config: CloudConfig, out: OutputManager) -> "AsyncTranslator":
        return cls(ArkTranslator(config), out)

    def submit(self, text: str, info: OverlayPosition) -> None:
        if self._shutdown:
            return
        text = text.strip()
        if not text:
            return
        with self.cache_lock:
            cached = self.cache.get(text)
        if cached is not None:
            self.out.draw_overlay(cached, info, immediate=False)
            return
        future = self.executor.submit(self.translator.translate_line, text)
        future.add_done_callback(
            lambda f, i=info, s=text: self._on_done(f, i, s)
        )

    def _on_done(self, future, info: OverlayPosition, source: str) -> None:
        try:
            result = future.result()
        except Exception as exc:  # noqa: BLE001
            result = f"（云端翻译失败：{type(exc).__name__}）"
        with self.cache_lock:
            self.cache[source] = result
        try:
            self.out.draw_overlay(result, info, immediate=False)
        except Exception:
            pass

    def shutdown(self) -> None:
        self._shutdown = True
        self.executor.shutdown(wait=False, cancel_futures=True)
