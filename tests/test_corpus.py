"""经典固定日志语料库测试（v2.6.0）。

用户定位（2026-12-12）：语料不是"高频日志自动沉淀"，而是**经典、固定、
不变的日志行**——dmesg 内核日志里大量行年年不变（fbcon/rfkill/Bluetooth
协议栈版本行等），这些行必须零延迟、零歧义、零 GPU 消耗地拿到译文。

聚焦领域（按用户要求）：Linux 内核日志 > AMD ROCm/GPU 日志 > 推理框架日志。
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from term_log_cn import corpus


class ExactCorpusTests(unittest.TestCase):
    def test_exact_fixed_line_hit(self):
        """经典固定行必须整行精确命中，译文一字不差。"""
        self.assertEqual(
            corpus.corpus_translate("fbcon: Deferring console take-over"),
            "fbcon：推迟控制台接管",
        )

    def test_hit_ignores_surrounding_whitespace(self):
        self.assertEqual(
            corpus.corpus_translate("  fbcon: Deferring console take-over  \n"),
            "fbcon：推迟控制台接管",
        )

    def test_miss_returns_empty(self):
        """非经典行（含变量）绝不误命中——留给规则/LLM。"""
        self.assertEqual(
            corpus.corpus_translate("usb 5-1.1: New USB device strings: Mfr=1"),
            "",
        )

    def test_empty_and_garbage_safe(self):
        self.assertEqual(corpus.corpus_translate(""), "")
        self.assertEqual(corpus.corpus_translate("   "), "")


class UserCorpusTests(unittest.TestCase):
    """用户可通过 ~/.termlogcn_corpus.json 扩充语料（语料调优入口）。"""

    def _with_user_file(self, entries: dict):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, ensure_ascii=False)
        return path

    def test_user_file_entries_take_effect(self):
        path = self._with_user_file(
            {"rocm: totally fixed line zzz": "ROCm 固定行译文"}
        )
        try:
            corpus.reload_user_corpus(path)
            self.assertEqual(
                corpus.corpus_translate("rocm: totally fixed line zzz"),
                "ROCm 固定行译文",
            )
        finally:
            corpus.reload_user_corpus(None)

    def test_user_file_overrides_builtin(self):
        """用户条目优先于内置条目（调优以用户为准）。"""
        path = self._with_user_file(
            {"fbcon: Deferring console take-over": "用户调优版译文"}
        )
        try:
            corpus.reload_user_corpus(path)
            self.assertEqual(
                corpus.corpus_translate("fbcon: Deferring console take-over"),
                "用户调优版译文",
            )
        finally:
            corpus.reload_user_corpus(None)

    def test_broken_user_file_ignored_safely(self):
        """坏文件绝不能搞挂翻译主路径。"""
        with mock.patch.dict(os.environ, {"TERMLOGCN_CORPUS_FILE": "/non/x.json"}):
            corpus.reload_user_corpus(None)
            self.assertEqual(
                corpus.corpus_translate("fbcon: Deferring console take-over"),
                "fbcon：推迟控制台接管",
            )

    def test_builtin_restored_after_reload(self):
        self.assertEqual(
            corpus.corpus_translate("fbcon: Deferring console take-over"),
            "fbcon：推迟控制台接管",
        )


class CorpusPriorityTests(unittest.TestCase):
    """语料命中优先于正则规则与 LLM，且必须瞬时返回。"""

    def test_translator_prefers_corpus_over_rules_and_llm(self):
        from term_log_cn.translator import LogTranslator

        class Boom:
            def translate_line(self, text):  # pragma: no cover
                raise AssertionError("语料命中不应触发 LLM")

        tr = LogTranslator(Boom())
        self.assertEqual(
            tr.instant_gloss("fbcon: Deferring console take-over"),
            "fbcon：推迟控制台接管",
        )
        self.assertEqual(
            tr.blocking_translate("fbcon: Deferring console take-over"),
            "fbcon：推迟控制台接管",
        )


if __name__ == "__main__":
    unittest.main()
