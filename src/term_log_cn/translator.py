"""翻译调度：本地规则优先，外部翻译器兜底。

target.md 铁律二：译文绝不阻塞原文。
- instant_gloss()：零 I/O、零延迟（本地规则 + 粗词典），parser 在写原文的
  同一次 write 里内联拼接。
- blocking_translate()：可能耗时 1–2 秒（LLM），只在后台工作线程里调用；
  译文就绪后由 OutputManager 的安全门补写，原文早已输出完毕。
"""

from __future__ import annotations

import re
from typing import Optional

from . import corpus
from .cloud import Translator
from .knowledge import KnowledgeStore
from .rules import generic_translate, local_translate, should_skip

# “翻译：/翻译结果：/译文：/Translation:” 类前缀（用户实测 gloss=翻译：amdgpu…）。
_GLOSS_PREFIX_RE = re.compile(r"^(?:翻译(?:结果)?|译文|译|Translation)\s*[:：]\s*")
# 思考/分析泄漏特征（用户实测 gloss=思考过程：…、gloss=The user wants…）。
_THINKING_MARK_RE = re.compile(
    r"思考过程|分析请求|翻译请求|让我|The user wants|reasoning|Reasoning"
)
# 看起来像思考/分析条目的行（编号列表、markdown、引用块）。
_MD_LINE_RE = re.compile(r"^(?:\d+\s*[.、)]|[-*+]\s+|#{1,6}\s+|\*\*)")


def sanitize_gloss(text: str) -> str:
    """净化模型输出：剥前缀、防思考泄漏、压成单行。

    2026-12-12 用户实测排障日志：模型偶发把思考/说明写进 content
    （"思考过程：…"、"翻译结果：\\n\\n…"、"The user wants…"、"翻译：xxx"），
    这些垃圾绝不能写到终端上（铁律一：原文之外不允许出现任何多余内容）。
    """
    text = (text or "").strip()
    if not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    if len(lines) == 1:
        out = lines[0]
    else:
        # 多行输出：思考泄漏或格式化回答。若带思考特征，只接受"不像
        # 分析条目"的含中文行；否则取最后一行含中文的文本。
        joined = "\n".join(lines)
        thinking = bool(_THINKING_MARK_RE.search(joined))
        out = ""
        for ln in reversed(lines):
            if not re.search(r"[\u4e00-\u9fff]", ln):
                continue
            if thinking and _MD_LINE_RE.match(ln):
                continue
            out = ln
            break
        if not out:
            return ""
    out = _GLOSS_PREFIX_RE.sub("", out).strip()
    # 译文必须是单行：任何残留换行都会破坏行尾叠加的布局。
    if "\n" in out:
        out = out.splitlines()[0].strip()
    return out


class LogTranslator:
    def __init__(
        self,
        translator: Optional[Translator],
        knowledge: Optional[KnowledgeStore] = None,
    ):
        self.translator = translator
        self.knowledge = knowledge

    @property
    def has_fallback(self) -> bool:
        return self.translator is not None

    def instant_entry(self, text: str) -> tuple[str, str]:
        """零延迟层完整结果：(译文, 教学提示)。

        优先级：内置经典语料 > 自进化知识库（技术译文+提示） > 正则规则。
        """
        if should_skip(text):
            return "", ""
        hit = corpus.corpus_translate(text)
        if hit:
            return hit, ""
        if self.knowledge is not None:
            entry = self.knowledge.get(text)
            if entry:
                return entry["gloss"], entry["hint"]
        return local_translate(text), ""

    def instant_gloss(self, text: str) -> str:
        """零延迟译文：语料/知识库/本地规则命中即时返回；否则空串。"""
        gloss, _hint = self.instant_entry(text)
        if gloss:
            return gloss
        if self.translator is None:
            # 没有配置 LLM 兜底时，退回粗词典（旧行为，零 I/O）。
            return generic_translate(text)
        # 有 LLM 兜底：留给异步路径，粗词典不抢位（铁律二）。
        return ""

    def blocking_translate(self, text: str) -> str:
        """阻塞译文：允许耗时，仅在后台线程调用。返回空串表示放弃。"""
        if should_skip(text):
            return ""
        gloss, _hint = self.instant_entry(text)
        if gloss:
            return gloss
        if self.translator is None:
            return ""
        try:
            return sanitize_gloss(self.translator.translate_line(text) or "")
        except Exception:
            return ""

    def translate(self, text: str) -> str:
        """同步入口（stdin 管道模式与兼容旧调用）：即时优先，兜底阻塞。"""
        instant = self.instant_gloss(text)
        if instant:
            return instant
        return self.blocking_translate(text)
