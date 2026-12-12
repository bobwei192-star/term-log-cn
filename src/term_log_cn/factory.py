"""LangGraph 式模型接入工厂（v2.6.0）。

模仿 langchain 的 init_chat_model / LangGraph 的模型配置方式：
同一入口 init_translator("provider:model") 接入本地模型与云端模型，
同一协议（OpenAI Chat Completions 兼容），provider 注册表 + 清晰的
参数优先级。本地推理只用 Gufo / Strata（用户约定，禁 llama.cpp/
Ollama/vLLM 引擎——注意 vLLM 这里只是本地端点协议兼容，不是引擎）。

优先级（provider 显式指定时）：
    显式 kwargs > spec 里的 model > 环境变量 > provider 预设 > ~/.termlogcn.json > 默认
provider 未指定时保持旧行为（环境变量 > ~/.termlogcn.json > 默认），
保证升级零破坏。

用法：
    init_translator("strata:qwen4-35b-a3b")            # 本地 Strata
    init_translator("gufo:qwen4-35b-a3b")              # 本地 Gufo
    init_translator("ark:doubao-seed-2-0-mini",
                    api_key="...")                     # 火山方舟云端
    init_translator()                                  # 读 TERMLOGCN_SPEC / 配置文件
"""

from __future__ import annotations

import os
from typing import Optional

from .cloud import (
    ChatCompletionsTranslator,
    CloudConfig,
    _is_local_url,
    _is_truthy,
    _read_config_file,
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
)

# provider 注册表：本地端点（Gufo/Strata 都把模型暴露在同地址）与云端预设。
# 未来新增 provider 只改这一张表。
PROVIDER_PRESETS: dict[str, dict] = {
    "strata": {
        "base_url": "http://127.0.0.1:8080/v1",
        "local": True,
        "timeout": 30,
        "model": None,  # 必须显式给出（或走 spec/env/文件）
    },
    "gufo": {
        "base_url": "http://127.0.0.1:8080/v1",
        "local": True,
        "timeout": 30,
        "model": None,
    },
    "ark": {
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "local": False,
        "timeout": 8,
        "model": "doubao-seed-2-0-mini",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "local": False,
        "timeout": 8,
        "model": None,
    },
}

ENV_API_KEY = ("TERMLOGCN_API_KEY", "ARK_API_KEY")
ENV_BASE_URL = ("TERMLOGCN_BASE_URL", "ARK_BASE_URL")
ENV_MODEL = ("TERMLOGCN_MODEL", "ARK_MODEL")
ENV_LOCAL = ("TERMLOGCN_LOCAL",)
ENV_TIMEOUT = ("TERMLOGCN_TIMEOUT",)
ENV_MAX_TOKENS = ("TERMLOGCN_MAX_TOKENS",)
ENV_SPEC = "TERMLOGCN_SPEC"


def _env_first(env_names: tuple[str, ...]) -> Optional[str]:
    for name in env_names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def _parse_spec(spec: str) -> tuple[str, Optional[str]]:
    """解析 "provider[:model]"；不认识的 provider 直接报 ValueError。"""
    provider, _, model = spec.partition(":")
    provider = provider.strip().lower()
    if provider not in PROVIDER_PRESETS:
        raise ValueError(
            f"未知 provider: {provider!r}（可选: {', '.join(sorted(PROVIDER_PRESETS))}）"
        )
    return provider, (model.strip() or None)


def init_translator(
    spec: Optional[str] = None,
    *,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: Optional[int] = None,
    max_tokens: Optional[int] = None,
    local: Optional[bool] = None,
    no_cloud: bool = False,
) -> Optional[ChatCompletionsTranslator]:
    """构建兜底翻译器。禁用（无 key 且非本地 / no_cloud）时返回 None。"""
    cfg = _read_config_file()
    spec = spec or os.environ.get(ENV_SPEC) or None

    provider: Optional[str] = None
    spec_model: Optional[str] = None
    if spec:
        provider, spec_model = _parse_spec(spec)
        preset = PROVIDER_PRESETS[provider]
        # provider 显式指定：preset 决定端点属性（file 只作 model/参数兜底）
        resolved_base = (
            base_url
            if base_url is not None
            else (_env_first(ENV_BASE_URL) or preset["base_url"])
        )
        resolved_model = (
            model
            if model is not None
            else (
                spec_model
                or _env_first(ENV_MODEL)
                or (str(cfg.get("model")) if cfg.get("model") else None)
                or preset["model"]
                or DEFAULT_MODEL
            )
        )
        resolved_local = (
            local
            if local is not None
            else (
                _is_truthy(_env_first(ENV_LOCAL) or "")
                or bool(preset["local"])
                or _is_local_url(resolved_base)
            )
        )
        resolved_api_key = (
            api_key if api_key is not None else (_env_first(ENV_API_KEY) or str(cfg.get("api_key") or ""))
        )
        raw_timeout = (
            timeout
            if timeout is not None
            else (_env_first(ENV_TIMEOUT) or cfg.get("timeout") or preset["timeout"])
        )
    else:
        # 未指定 provider：完全沿用旧行为（env > file > 默认），升级零破坏。
        preset = {}
        resolved_base = (
            base_url
            if base_url is not None
            else (_env_first(ENV_BASE_URL) or str(cfg.get("base_url") or DEFAULT_BASE_URL))
        )
        resolved_model = (
            model
            if model is not None
            else (
                spec_model
                or _env_first(ENV_MODEL)
                or (str(cfg.get("model")) if cfg.get("model") else DEFAULT_MODEL)
            )
        )
        resolved_local = (
            local
            if local is not None
            else (
                _is_truthy(_env_first(ENV_LOCAL) or "")
                or _is_truthy(str(cfg.get("local") or ""))
                or _is_local_url(resolved_base)
            )
        )
        resolved_api_key = (
            api_key if api_key is not None else (_env_first(ENV_API_KEY) or str(cfg.get("api_key") or ""))
        )
        raw_timeout = (
            timeout if timeout is not None else (_env_first(ENV_TIMEOUT) or cfg.get("timeout"))
        )

    try:
        resolved_timeout = max(1, int(raw_timeout))
    except (TypeError, ValueError):
        resolved_timeout = preset.get("timeout") or (30 if resolved_local else 8)

    raw_max_tokens = max_tokens if max_tokens is not None else _env_first(ENV_MAX_TOKENS) or cfg.get("max_tokens")
    try:
        resolved_max_tokens = int(raw_max_tokens) if raw_max_tokens else 512
    except (TypeError, ValueError):
        resolved_max_tokens = 512

    enabled = (bool(resolved_api_key) or resolved_local) and not no_cloud
    if not enabled:
        return None

    return ChatCompletionsTranslator(
        CloudConfig(
            enabled=True,
            api_key=resolved_api_key,
            base_url=resolved_base.rstrip("/"),
            model=resolved_model,
            timeout=resolved_timeout,
            max_tokens=resolved_max_tokens,
            local=resolved_local,
        )
    )
