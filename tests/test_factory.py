"""LangGraph 式模型接入工厂测试（v2.6.0）。

模仿 langchain 的 init_chat_model / LangGraph 的模型配置方式：
`init_translator("provider:model", **overrides)`，provider 注册表 + 
参数优先级（显式参数 > spec > 环境变量 > ~/.termlogcn.json > 预设）。
本地模型与云端模型同一入口、同一协议（OpenAI Chat Completions 兼容）。
"""

import os
import unittest
from unittest import mock

from term_log_cn import factory


class SpecParsingTests(unittest.TestCase):
    def test_strata_spec_builds_local_translator(self):
        tr = factory.init_translator("strata:qwen4-35b-a3b")
        self.assertIsNotNone(tr)
        self.assertEqual(tr.config.base_url, "http://127.0.0.1:8080/v1")
        self.assertEqual(tr.config.model, "qwen4-35b-a3b")
        self.assertTrue(tr.config.local)

    def test_gufo_spec_uses_local_endpoint(self):
        tr = factory.init_translator("gufo:qwen4-35b-a3b")
        self.assertIsNotNone(tr)
        self.assertTrue(tr.config.local)
        self.assertIn("127.0.0.1", tr.config.base_url)

    def test_ark_spec_without_key_is_disabled(self):
        """云端 provider 没有 key：禁用（返回 None），绝不报错崩终端。"""
        with mock.patch.dict(os.environ, {k: "" for k in
                ("TERMLOGCN_API_KEY", "ARK_API_KEY", "TERMLOGCN_SPEC")}):
            self.assertIsNone(factory.init_translator("ark:doubao-seed-2-0-mini"))

    def test_ark_spec_with_key_builds_cloud_translator(self):
        tr = factory.init_translator(
            "ark:doubao-seed-2-0-mini", api_key="test-key-123"
        )
        self.assertIsNotNone(tr)
        self.assertIn("volces.com", tr.config.base_url)
        self.assertEqual(tr.config.api_key, "test-key-123")
        self.assertFalse(tr.config.local)

    def test_unknown_provider_raises_value_error(self):
        with self.assertRaises(ValueError):
            factory.init_translator("nosuch:model-x")

    def test_spec_without_model_uses_provider_default(self):
        tr = factory.init_translator("strata")
        self.assertIsNotNone(tr)
        self.assertEqual(tr.config.base_url, "http://127.0.0.1:8080/v1")


class PrecedenceTests(unittest.TestCase):
    def test_explicit_kwargs_override_spec(self):
        tr = factory.init_translator(
            "strata:qwen4-35b-a3b",
            base_url="http://127.0.0.1:9999/v1",
            timeout=7,
            max_tokens=100,
        )
        self.assertEqual(tr.config.base_url, "http://127.0.0.1:9999/v1")
        self.assertEqual(tr.config.timeout, 7)
        self.assertEqual(tr.config.max_tokens, 100)

    def test_env_spec_respected(self):
        env = {"TERMLOGCN_SPEC": "strata:env-model"}
        with mock.patch.dict(os.environ, env):
            tr = factory.init_translator()
        self.assertIsNotNone(tr)
        self.assertEqual(tr.config.model, "env-model")

    def test_explicit_beats_env(self):
        env = {"TERMLOGCN_SPEC": "strata:env-model"}
        with mock.patch.dict(os.environ, env):
            tr = factory.init_translator("strata:explicit-model")
        self.assertEqual(tr.config.model, "explicit-model")

    def test_local_url_forces_local_flag(self):
        tr = factory.init_translator(
            "ark:any-model", base_url="http://localhost:1234/v1", api_key="k"
        )
        self.assertTrue(tr.config.local)

    def test_no_cloud_flag_disables_everything(self):
        tr = factory.init_translator("strata:m", no_cloud=True)
        self.assertIsNone(tr)


class IntegrationTests(unittest.TestCase):
    def test_factory_result_feeds_log_translator(self):
        """工厂产物可直接交给 LogTranslator（接口一致）。"""
        from term_log_cn.translator import LogTranslator

        tr = factory.init_translator("strata:qwen4-35b-a3b")
        lt = LogTranslator(tr)
        self.assertTrue(lt.has_fallback)


if __name__ == "__main__":
    unittest.main()
