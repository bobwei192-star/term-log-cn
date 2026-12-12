"""自进化机制测试（v2.7.0）：闲时把译过的日志行深加工为知识库。

用户定义（2026-12-12）：
- 闲的时候把 dump 过的翻译日志拿出来，用更好的形式重新翻译保存
  （不只是直译，而是**技术翻译**）；
- 行尾有余量时还能给出更好的提示（一句话让看的人深入理解这行日志）；
- 下次同样的行再出现，直接零延迟上更好的译文 + 提示，不再耗 GPU。

铁律不变：学习完全发生在后台/空闲期，绝不阻塞原文。
"""

import json
import os
import tempfile
import threading
import time
import unittest

from term_log_cn import knowledge


class KnowledgeStoreTests(unittest.TestCase):
    def _store(self, tmp: str) -> knowledge.KnowledgeStore:
        return knowledge.KnowledgeStore(os.path.join(tmp, "k.json"))

    def test_put_get_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = self._store(tmp)
            st.put("usb 5-1: reset device", "usb 5-1：复位设备", "复位通常由驱动超时触发")
            self.assertEqual(
                st.get("usb 5-1: reset device"),
                {"gloss": "usb 5-1：复位设备", "hint": "复位通常由驱动超时触发"},
            )

    def test_get_miss_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(self._store(tmp).get("nope"))

    def test_persisted_to_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "k.json")
            KnowledgeStore = knowledge.KnowledgeStore
            KnowledgeStore(path).put("a line", "译文", "提示")
            # 新实例从磁盘恢复
            self.assertEqual(
                KnowledgeStore(path).get("a line"),
                {"gloss": "译文", "hint": "提示"},
            )

    def test_corrupt_file_ignored_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "k.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{broken json")
            st = knowledge.KnowledgeStore(path)
            self.assertIsNone(st.get("x"))
            st.put("x", "译", "")  # 之后还能正常写
            self.assertEqual(st.get("x"), {"gloss": "译", "hint": ""})


class JournalTests(unittest.TestCase):
    def test_append_and_load_unique_ordered(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "j.jsonl")
            knowledge.journal_append(path, "line A", "译A")
            knowledge.journal_append(path, "line B", "译B")
            knowledge.journal_append(path, "line A", "译A2")
            entries = knowledge.load_journal(path)
            # 去重、保序（后写覆盖）
            self.assertEqual(
                entries,
                [("line A", "译A2"), ("line B", "译B")],
            )

    def test_load_missing_file_empty(self):
        self.assertEqual(knowledge.load_journal("/non/j.jsonl"), [])

    def test_variable_heavy_lines_skipped(self):
        """变量密集（地址/计数）的行不值得深加工：整行精确命中概率太低。"""
        self.assertTrue(knowledge.variable_heavy(
            "audit(1797054167.111:259): apparmor=DENIED op=mount class=mount"))
        self.assertTrue(knowledge.variable_heavy(
            "python[475319]: segfault at 41 ip 00007367010 sp 00007ffc60 error 4"))
        self.assertFalse(knowledge.variable_heavy(
            "fbcon: Deferring console take-over"))


class EnrichTests(unittest.TestCase):
    def test_enrich_entry_parses_llm_json(self):
        def llm(text):
            return '{"gloss": "fbcon：推迟控制台接管（等用户态 fbcon 驱动接管前由内核暂管）", "hint": "说明 amdgpu 已注册 framebuffer 但把接管延迟到后期，属正常流程"}'

        out = knowledge.enrich_entry(llm, "fbcon: Deferring console take-over", "")
        self.assertIsNotNone(out)
        gloss, hint = out
        self.assertIn("推迟控制台接管", gloss)
        self.assertIn("amdgpu", hint)
        self.assertNotIn("\n", gloss)
        self.assertNotIn("\n", hint)

    def test_enrich_invalid_output_returns_none(self):
        self.assertIsNone(knowledge.enrich_entry(lambda t: "我不会 JSON", "line", ""))

    def test_enrich_thinking_leak_sanitized(self):
        def llm(text):
            return "思考过程：用户要翻译……\n{\"gloss\": \"直译内容\", \"hint\": \"\"}"

        out = knowledge.enrich_entry(llm, "some line", "")
        self.assertIsNotNone(out)
        self.assertEqual(out[0], "直译内容")

    def test_worker_processes_idle_journal_into_knowledge(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = os.path.join(tmp, "j.jsonl")
            kpath = os.path.join(tmp, "k.json")
            knowledge.journal_append(jpath, "a fixed log line", "旧直译")
            knowledge.journal_append(
                jpath, "audit(1.2:3): apparmor=DENIED x=0000 y=1111 z=2222 w=3333", "变量行"
            )
            worker = knowledge.EnrichWorker(
                journal_path=jpath,
                store=knowledge.KnowledgeStore(kpath),
                llm_call=lambda text: '{"gloss": "技术译文", "hint": "教学提示"}',
                gap_seconds=0.0,
            )
            worker.set_idle(True)  # 闲时才处理
            worker.process_once()
            self.assertEqual(
                worker.store.get("a fixed log line"),
                {"gloss": "技术译文", "hint": "教学提示"},
            )
            # 变量密集行被跳过：知识库里没有，也没有被反复消耗
            self.assertIsNone(worker.store.get(
                "audit(1.2:3): apparmor=DENIED x=0000 y=1111 z=2222 w=3333"))

    def test_worker_skips_already_known_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = os.path.join(tmp, "j.jsonl")
            kpath = os.path.join(tmp, "k.json")
            knowledge.journal_append(jpath, "known line", "旧直译")
            store = knowledge.KnowledgeStore(kpath)
            store.put("known line", "已有知识", "")
            worker = knowledge.EnrichWorker(
                journal_path=jpath, store=store, llm_call=lambda t: "",
                gap_seconds=0.0,
            )
            self.assertFalse(worker.process_once())


if __name__ == "__main__":
    unittest.main()
