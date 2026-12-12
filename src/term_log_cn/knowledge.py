"""自进化知识库（v2.7.0）：闲时把译过的日志行深加工沉淀。

机制（2026-12-12 用户定义）：
    1. journal：每个经 LLM 翻译的日志行记入 ~/.termlogcn_journal.jsonl；
    2. 闲时（终端无输出、译文队列为空）EnrichWorker 后台线程取出行，
       用"技术翻译 + 教学提示"的深加工提示词重新翻译，存入知识库
       ~/.termlogcn_knowledge.json；
    3. 知识库命中的行下次出现时**零延迟**上更好的译文，行尾有余量时
       追加提示（分隔符 ｜），不再消耗 GPU。

取舍与边界：
    - 只深加工"经典固定行"：变量密集的行（地址/时间戳/计数）整行重复
      概率太低，深加工纯属浪费（variable_heavy 过滤）；
    - 学习只发生在空闲期，绝不阻塞原文（铁律一/二）；
    - 内置人工语料（corpus.py）优先于自动学习结果；
    - 文件损坏安全忽略，绝不影响翻译主路径。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Callable, Optional

from .debug import log as dlog

JOURNAL_DEFAULT = os.path.expanduser("~/.termlogcn_journal.jsonl")
KNOWLEDGE_DEFAULT = os.path.expanduser("~/.termlogcn_knowledge.json")

JOURNAL_MAX_BYTES = 2 * 1024 * 1024   # journal 超过 2MB 砍掉最旧的一半
ENRICH_GAP_SECONDS = 1.0              # 两条深加工之间的间隔（给 GPU 喘息）
ENRICH_IDLE_SECONDS = 4.0             # 终端静默多久算"闲"

# 变量密集行过滤：地址 / 大数 / 时间戳过多 → 整行重复概率低，不值得深加工
_VAR_TOKEN_RE = re.compile(r"\b0x[0-9a-fA-F]{4,}\b|\b\d{3,}\b|\b[0-9a-f]{8,}\b")

ENRICH_SYSTEM_PROMPT = (
    "你是 Linux 内核、AMD ROCm/GPU 与 AI 推理框架的资深工程师。"
    "用户给你一行英文技术日志和它现有的直译，请输出一个 JSON 对象（单行，"
    "不要输出 JSON 以外的任何文字）："
    '{"gloss": "更准确、更专业的单行中文技术翻译", '
    '"hint": "一句不超过40个汉字的中文提示，点出这行日志的背景、成因或'
    '读者应当注意什么，帮助读者深入理解；没有可讲的就是空字符串"}'
    "技术标识符保留原样（如 usb、amdgpu、WQ_UNBOUND、overlayfs）。"
)


def variable_heavy(line: str) -> bool:
    """变量密集的行不值得整行沉淀。"""
    return len(_VAR_TOKEN_RE.findall(line)) >= 3


class KnowledgeStore:
    """行 → {gloss, hint} 的持久化知识库。损坏安全、原子写。"""

    def __init__(self, path: str = KNOWLEDGE_DEFAULT):
        self.path = path
        self.lock = threading.Lock()
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                self._data = {
                    str(k): {
                        "gloss": str(v.get("gloss", "")).strip(),
                        "hint": str(v.get("hint", "")).strip(),
                    }
                    for k, v in data.items()
                    if isinstance(v, dict) and str(v.get("gloss", "")).strip()
                }
        except FileNotFoundError:
            self._data = {}
        except Exception:
            self._data = {}  # 损坏安全：绝不影响翻译主路径

    def get(self, line: str) -> Optional[dict]:
        with self.lock:
            entry = self._data.get(line.strip())
        if not entry:
            return None
        return {"gloss": entry["gloss"], "hint": entry["hint"]}

    def put(self, line: str, gloss: str, hint: str) -> None:
        with self.lock:
            self._data[line.strip()] = {
                "gloss": gloss.strip(),
                "hint": hint.strip(),
            }
            snapshot = dict(self._data)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(snapshot, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def __len__(self) -> int:
        with self.lock:
            return len(self._data)


_journal_lock = threading.Lock()


def journal_append(path: str, line: str, gloss: str) -> None:
    """记录一行"已翻译过的日志"（JSONL 追加，容量封顶）。"""
    try:
        with _journal_lock:
            if os.path.exists(path) and os.path.getsize(path) > JOURNAL_MAX_BYTES:
                _trim_journal(path)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"l": line, "g": gloss}, ensure_ascii=False) + "\n")
    except Exception:
        pass  # 学习通道绝不干扰主路径


def _trim_journal(path: str) -> None:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
        keep = lines[len(lines) // 2:]
        with open(path, "w", encoding="utf-8") as fh:
            fh.writelines(keep)
    except Exception:
        pass


def load_journal(path: str) -> list[tuple[str, str]]:
    """读取 journal：去重保序、后写覆盖，返回 [(行, 最近直译)]。"""
    seen: dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    item = json.loads(raw)
                except Exception:
                    continue
                line = str(item.get("l", "")).strip()
                if line:
                    seen[line] = str(item.get("g", "")).strip()
    except FileNotFoundError:
        return []
    except Exception:
        return []
    return list(seen.items())


def enrich_entry(
    llm_call: Callable[[str], str], line: str, base_gloss: str
) -> Optional[tuple[str, str]]:
    """闲时深加工：一次 LLM 调用产出 (技术译文, 教学提示)；失败返回 None。"""
    from .translator import sanitize_gloss

    user = f"日志行：{line}\n现有直译：{base_gloss or '（无）'}"
    try:
        reply = llm_call(user)
    except Exception:
        return None
    if not reply:
        return None
    # 从回复中提取第一个 JSON 对象（容忍思考型模型的前后杂讯）。
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except Exception:
        return None
    gloss = sanitize_gloss(str(data.get("gloss", "")))
    hint = sanitize_gloss(str(data.get("hint", "")))
    if not gloss:
        return None
    return gloss, hint


class EnrichWorker:
    """闲时深加工线程：终端静默时逐行把 journal 沉淀进知识库。"""

    def __init__(
        self,
        journal_path: str = JOURNAL_DEFAULT,
        store: Optional[KnowledgeStore] = None,
        llm_call: Optional[Callable[[str], str]] = None,
        gap_seconds: float = ENRICH_GAP_SECONDS,
    ):
        self.journal_path = journal_path
        self.store = store or KnowledgeStore()
        self._llm_call = llm_call or (lambda text: "")
        self.gap_seconds = gap_seconds
        self._idle = threading.Event()
        self._stop = threading.Event()
        self._skip: set[str] = set()
        self._thread: Optional[threading.Thread] = None

    # -- 生命周期 ------------------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, daemon=True, name="termlogcn-enrich"
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._idle.set()

    # -- 状态 ----------------------------------------------------------
    def set_idle(self, idle: bool) -> None:
        if idle:
            self._idle.set()
        else:
            self._idle.clear()

    # -- 主循环 --------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._idle.wait(timeout=2.0):
                continue
            if self._stop.is_set():
                return
            try:
                self.process_once()
            except Exception:
                pass
            # 空闲间隙：让 GPU 随时可以让位给前台翻译
            if self.gap_seconds:
                time.sleep(self.gap_seconds)

    def process_once(self) -> bool:
        """处理一条候选；返回是否真的深加工了一条。"""
        if self._llm_call is None:
            return False
        for line, base_gloss in load_journal(self.journal_path):
            if line in self._skip:
                continue
            if self.store.get(line) is not None:
                self._skip.add(line)      # 已有知识
                continue
            if variable_heavy(line):
                self._skip.add(line)      # 变量密集，不值得沉淀
                continue
            if not self._idle.is_set():
                return False              # 终端又开始输出了：让路
            result = enrich_entry(self._llm_call, line, base_gloss)
            if result:
                self.store.put(line, result[0], result[1])
                dlog("KNOWLEDGE_ENRICHED", plain=line[:50])
            else:
                self._skip.add(line)      # 失败不重试，避免死循环
            return True
        return False
