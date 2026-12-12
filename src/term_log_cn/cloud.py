"""外部兜底翻译器：火山方舟 / 本地 vLLM / Ollama / llama.cpp 等。

抽象出 Translator 协议：本地规则未命中时调用外部翻译器。
实现是 OpenAI Chat Completions 兼容客户端，同步调用——因为译文必须与
原文在同一次 write 中拼接，绝不允许先写原文再回跳光标补译文。

配置优先级：环境变量 > ~/.termlogcn.json > 默认值。
本地地址（localhost / 127.0.0.1 / ::1）无需 api_key 即可启用。
"""

from __future__ import annotations

import json
import os
import threading
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable

from .output import OutputManager
from .width import OverlayPosition

SYSTEM_PROMPT = (
    "你是技术日志逐行直译器。把用户给出的单行英文日志逐字翻译成中文。"
    "只输出中文译文，不要解释原因，不要补充修复建议，不要输出多余前缀。"
    "不要重复原文里的时间戳、方括号编号、行号等前缀部分，只翻译有实际内容的部分。"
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
    max_tokens: int = 256
    local: bool = False


CONFIG_FILE = os.path.expanduser("~/.termlogcn.json")
DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_MODEL = "doubao-seed-2-0-mini"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _read_config_file() -> dict:
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _is_local_url(url: str) -> bool:
    try:
        return urllib.parse.urlparse(url).hostname in LOCAL_HOSTS
    except Exception:
        return False


def load_cloud_config(no_cloud: bool) -> CloudConfig:
    """读取环境变量 + ~/.termlogcn.json，组装兼容 Chat Completions 的配置。

    本地模型（vLLM / Ollama / llama.cpp）通常不需要 key：只要 base_url 是
    本机地址，或显式设置 local=true，就会启用兜底。
    """
    cfg = _read_config_file()

    def pick(env_names: tuple[str, ...], key: str, default: str = "") -> str:
        for name in env_names:
            value = os.environ.get(name)
            if value:
                return value
        value = cfg.get(key)
        if value is None or value == "":
            return default
        return str(value)

    api_key = pick(("TERMLOGCN_API_KEY", "ARK_API_KEY"), "api_key")
    base_url = pick(
        ("TERMLOGCN_BASE_URL", "ARK_BASE_URL"), "base_url", DEFAULT_BASE_URL
    ).rstrip("/")
    model = pick(("TERMLOGCN_MODEL", "ARK_MODEL"), "model", DEFAULT_MODEL)

    local_flag = pick(("TERMLOGCN_LOCAL",), "local")
    local = _is_truthy(local_flag) or _is_local_url(base_url)

    timeout_raw = pick(("TERMLOGCN_TIMEOUT",), "timeout")
    default_timeout = 30 if local else 8  # 本地大模型首次推理可能较慢
    try:
        timeout = int(timeout_raw) if timeout_raw else default_timeout
    except ValueError:
        timeout = default_timeout
    timeout = max(1, timeout)

    max_tokens_raw = pick(("TERMLOGCN_MAX_TOKENS",), "max_tokens")
    try:
        # 思考型模型（thinking on）会先消耗推理 token，默认要给足。
        max_tokens = int(max_tokens_raw) if max_tokens_raw else 512
    except ValueError:
        max_tokens = 512

    return CloudConfig(
        enabled=(bool(api_key) or local) and not no_cloud,
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout=timeout,
        max_tokens=max_tokens,
        local=local,
    )


def _is_truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


class ChatCompletionsTranslator:
    """OpenAI Chat Completions 兼容的同步翻译器。

    兼容火山方舟、vLLM、Ollama(/v1)、llama.cpp server 等；本地端点无需 key。
    """

    def __init__(self, config: CloudConfig):
        self.config = config

    def translate_line(self, text: str) -> str:
        return self.complete(text)

    def complete(self, text: str, system: Optional[str] = None) -> str:
        """通用补全：默认用直译系统提示词；自进化深加工可传入自定义 system。"""
        url = self.config.base_url
        if not url.endswith("/chat/completions"):
            url = url + "/chat/completions"
        body = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system or SYSTEM_PROMPT},
                {"role": "user", "content": text[:1500]},
            ],
            "temperature": 0,
            "max_tokens": self.config.max_tokens,
            "stream": False,
        }
        if self.config.local:
            # 本地推理（vLLM/Strata 系）：关掉思考模式。思考型模型会把
            # max_tokens 花在推理上，实测每行 16s→9s，且 content 可能为空。
            body["chat_template_kwargs"] = {"enable_thinking": False}
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        request = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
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
            # 思考型模型（thinking on）可能把 max_tokens 全部花在
            # reasoning_content 上，content 为空。从思考内容里提取最后
            # 一行含中文的文本作为译文兜底。
            reasoning = str(message.get("reasoning_content") or "").strip()
            result = _extract_cjk_tail(reasoning)
        if not result:
            raise RuntimeError("响应内容为空")
        return result


def _extract_cjk_tail(text: str) -> str:
    """从思考内容里取最后一行含中文的文本（去掉引号与说明前缀）。"""
    import re

    for line in reversed([ln.strip() for ln in text.splitlines() if ln.strip()]):
        if re.search(r"[\u4e00-\u9fff]", line):
            line = line.strip("\"'“”‘’")
            line = re.sub(r"^(?:译文|翻译|Translation)[:：]\s*", "", line)
            line = line.strip("\"'“”‘’")
            return line
    return ""


# 兼容旧代码/旧文档里的名字。
ArkTranslator = ChatCompletionsTranslator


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
        return cls(ChatCompletionsTranslator(config), out)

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
