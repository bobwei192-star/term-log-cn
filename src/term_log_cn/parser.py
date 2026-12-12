"""PTY 输出解析：跳过提示符/命令回显，全屏程序直通。

通过注入 PS1/PS2 里的 OSC 标记识别提示符；遇到 alt-screen 序列时
认为进入 vim/top/htop 等全屏程序，输出直接透传不做翻译。

真实终端的坑（本版修复/防回归）：
  1) readline 在显示 PS1 时会吞掉 \\x01/\\x02，所以 PTY 里实际流出的标记
     可能不带首尾这两个字节。匹配时同时接受"带"和"不带"两种形式。
  2) less/vim 退出时若 ALT_OFF 没被捕获，会让 in_alt_screen 永久为 True，
     之后所有输出都直通、零译文。因此在遇到提示符标记时强制重置该状态。
  3) sudo 的 `Password:` 提示符不带换行符。如果行缓冲一直等换行，
     提示符会迟迟不显示（用户实测盲输密码导致认证失败）。因此引入
     部分行空闲刷新：缓冲超过 120ms 没有后续字节就原样写出。
  4) 铁律二：原文立即输出；本地规则译文内联；LLM 兜底译文交后台线程，
     就绪后由 OutputManager 安全门补写。
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Callable

from .debug import log as dlog
from .output import OutputManager

# 完整标记（readline 可能吞掉首尾 \x01/\x02）
PROMPT_MARKER = b"\x01\x1b]1337;TERMLOGCN-PROMPT\x07\x02"
CONT_MARKER = b"\x01\x1b]1337;TERMLOGCN-CONT\x07\x02"
# 裸标记：PTY 里 readline 处理后的实际形态（无首尾控制字节）
PROMPT_MARKER_BARE = b"\x1b]1337;TERMLOGCN-PROMPT\x07"
CONT_MARKER_BARE = b"\x1b]1337;TERMLOGCN-CONT\x07"
ALT_ON = b"\x1b[?1049h"
ALT_OFF = b"\x1b[?1049l"

# (标记, 类型) —— 裸标记优先匹配（更短、在完整标记内部也能命中）
_MARKERS: list[tuple[bytes, str]] = [
    (PROMPT_MARKER_BARE, "prompt"),
    (CONT_MARKER_BARE, "prompt"),
    (PROMPT_MARKER, "prompt"),
    (CONT_MARKER, "prompt"),
    (ALT_ON, "alt_on"),
    (ALT_OFF, "alt_off"),
]

# 兜底提示符识别：真实终端里 OSC 标记偶尔会被 readline 重绘吃掉。
# 看到 `user@host:~$` / `user@host:~#` / `> ` 这类独立提示符行时，
# 主动进入 prompt 模式，保证紧随其后的命令回显原样透传、绝不翻译。
PROMPT_ONLY_RE = re.compile(r"^[\w.-]+@[\w.-]+:[^\s]*[#$]\s*$")
PS2_ONLY_RE = re.compile(r"^>\s*$")

# bash 命令输出前的固定前缀：一个或多个私有模式开/关 + 一个回车
# （\x1b[?2004l\r）。见 _consume_output 里的处理。
_LEADING_TOGGLE_CR = re.compile(rb"^(?:\x1b\[\?[0-9;]+[hl])+\r")

# 部分行（无换行）空闲多久后原样刷出：sudo Password: 提示符场景。
PARTIAL_FLUSH_IDLE = 0.12

# 译文任务积压上限：超出即丢最旧的行。它们早已滚出屏幕（记录链
# maxlen=128 也会先把它们驱逐），翻译它们纯属浪费本地推理算力。
GLOSS_QUEUE_MAX = 64

# 兜底翻译并发数：本地 GPU 推理（Strata/Gufo）单请求 GPU 利用率不满，
# 多并发可显著提高吞吐（2026-12-12：4→8，用户实测要求）。远程 API
# 同样受益；过高会加剧显存/限流压力，收益递减。
GLOSS_WORKERS = 8


class _CallableShim:
    """兼容旧接口：parser 收到普通 callable 时，把它当即时译文用。"""

    def __init__(self, fn: Callable[[str], str]):
        self.fn = fn

    @property
    def has_fallback(self) -> bool:
        return False

    def instant_gloss(self, text: str) -> str:
        try:
            return self.fn(text) or ""
        except Exception:
            return ""

    def instant_entry(self, text: str) -> tuple[str, str]:
        return self.instant_gloss(text), ""

    def blocking_translate(self, text: str) -> str:
        return ""


class OutputParser:
    def __init__(
        self,
        out: OutputManager,
        translator,  # LogTranslator 或 Callable[[str], str]（兼容旧测试）
        enrich_worker=None,  # 闲时深加工线程（自进化，v2.7.0）；测试可不传
    ):
        if callable(translator) and not hasattr(translator, "instant_gloss"):
            translator = _CallableShim(translator)
        self.out = out
        self.translator = translator
        self.buf = bytearray()
        self.line_buf = bytearray()
        self.mode = "output"  # output | prompt
        self.in_alt_screen = False
        self.stats = {
            "bytes": 0,
            "lines": 0,
            "gloss": 0,
            "prompts": 0,
            "alt_on": 0,
            "gloss_dropped": 0,
        }
        self._mutex = threading.Lock()
        self._last_feed = time.monotonic()
        self.out.on_async_gloss = self._on_async_gloss
        # 自进化（v2.7.0）：闲时深加工线程，tick() 检测到终端静默且
        # 译文队列为空时放行；学习通道绝不阻塞原文（铁律一/二）。
        self._enrich = enrich_worker
        # LLM 兜底译文：有界"最新行优先"工作队列（4 个工作线程）。
        # 2026-12-12 用户实测（655 行 dmesg）：旧的 ThreadPoolExecutor 按
        # FIFO 提交，就绪的全是已滚出屏幕的行；加上记录链 128 条上限的
        # 驱逐，屏幕上的行 30 分钟拿不到译文。现在永远优先翻最新行，
        # 积压超过 GLOSS_QUEUE_MAX 就丢最旧的（已不可见，翻了也补不上）。
        self._gloss_q: deque = deque()
        self._gloss_lock = threading.Lock()
        self._wake = threading.Event()
        self._closing = False
        self._workers = [
            threading.Thread(
                target=self._gloss_worker,
                daemon=True,
                name=f"termlogcn-gloss-{n}",
            )
            for n in range(GLOSS_WORKERS)
        ]
        for t in self._workers:
            t.start()

    # ------------------------------------------------------------------
    # 主解析路径
    # ------------------------------------------------------------------
    def feed(self, data: bytes) -> None:
        with self._mutex:
            self._last_feed = time.monotonic()
            self.buf.extend(data)
            self.stats["bytes"] += len(data)
            while True:
                found = self._next_marker()
                if not found:
                    self._consume_no_marker()
                    return
                idx, kind, marker_len, marker = found
                chunk = bytes(self.buf[:idx])
                del self.buf[:idx + marker_len]
                self._consume_chunk(chunk)
                if kind == "prompt":
                    self.stats["prompts"] += 1
                    self._flush_partial()
                    self.mode = "prompt"
                    # 关键修复：看到新提示符说明已退出全屏程序，清除可能卡死的直通态。
                    if self.in_alt_screen:
                        self.in_alt_screen = False
                        dlog("alt_screen_reset_by_prompt")
                elif kind == "alt_on":
                    self.stats["alt_on"] += 1
                    self.in_alt_screen = True
                    self.out.write_raw(marker)
                elif kind == "alt_off":
                    self.in_alt_screen = False
                    self.out.write_raw(marker)

    def tick(self) -> None:
        """空闲维护：部分行刷新 + 异步译文安全门补写 + 闲时标志。

        由外层包装循环（select 超时约 0.2s）周期性调用，不引入额外线程。
        """
        self._flush_partial_if_idle()
        try:
            self.out.flush_pending()
        except Exception:
            pass
        # 闲时判定：终端静默超 ENRICH_IDLE_SECONDS 且译文队列已清空。
        # 学习通道此时才允许占用 GPU；终端一动立即让路。
        if self._enrich is not None:
            from . import knowledge as _knowledge

            idle = (
                time.monotonic() - self._last_feed > _knowledge.ENRICH_IDLE_SECONDS
                and not self._gloss_q
            )
            try:
                self._enrich.set_idle(idle)
            except Exception:
                pass

    def close(self) -> None:
        self._closing = True
        self._wake.set()
        if self._enrich is not None:
            try:
                self._enrich.stop()
            except Exception:
                pass

    def _on_async_gloss(self) -> None:
        self.stats["gloss"] += 1

    def _next_marker(self):
        candidates = []
        for marker, kind in _MARKERS:
            idx = self.buf.find(marker)
            if idx >= 0:
                candidates.append((idx, kind, len(marker), marker))
        if not candidates:
            return None
        # 同一位置优先取更长的完整标记，避免把完整标记切成裸标记+残留。
        return min(candidates, key=lambda item: (item[0], -item[2]))

    def _consume_no_marker(self) -> None:
        if not self.buf:
            return
        chunk = bytes(self.buf)
        self.buf.clear()
        self._consume_chunk(chunk)

    def _consume_chunk(self, chunk: bytes) -> None:
        if not chunk:
            return
        if self.mode == "prompt":
            # 提示符与命令回显：原样透传给用户看，但不翻译、不加译文。
            if b"\n" in chunk:
                head, rest = chunk.split(b"\n", 1)
                self.out.write_raw(head + b"\n")
                self.mode = "output"
                if rest:
                    self._consume_output(rest)
            else:
                self.out.write_raw(chunk)
            return
        if self.in_alt_screen:
            self.out.write_raw(chunk)
            return
        self._consume_output(chunk)

    def _consume_output(self, chunk: bytes) -> None:
        self.line_buf.extend(chunk)
        while b"\n" in self.line_buf:
            line, rest = bytes(self.line_buf).split(b"\n", 1)
            self.line_buf = bytearray(rest)
            # bash 在每条命令输出前发 \x1b[?2004l\r（bracketed paste 关闭
            # + 回车重绘）。若粘进日志行 raw，行中裸 \r 会判断链、锚点
            # 作废，第一行输出的译文永远补不上（v2.7.0 真实 PTY 实测）。
            # 处理：前缀原样写出（原文逐字），日志行单独成记录。
            m = _LEADING_TOGGLE_CR.match(line)
            if m:
                if m.end() == len(line):
                    # 前缀后还没有内容：先写出前缀，继续等 \n 后的正文
                    self.out.write_raw(line)
                    continue
                self.out.write_raw(line[: m.end()])
                line = line[m.end():]
            self._emit_line(line + b"\n")

    def _flush_partial(self) -> None:
        """提示符标记前的残留字节：原样写出，绝不强加换行。

        bash 5.2 显示提示符前会先发 \\x1b[?2004h（bracketed paste 开启，
        无换行）；若在这里强加 \\n，每次显示提示符都会多出一个空行
        （2026-12-12 用户实测）。残留属于提示符区域，本来就不是翻译目标。
        """
        if not self.line_buf:
            return
        line = bytes(self.line_buf)
        self.line_buf.clear()
        self.stats["lines"] += 1
        self.out.write_raw(line)

    def _flush_partial_if_idle(self) -> None:
        """部分行空闲刷新：sudo Password: 这类不带换行的提示符必须及时显示。

        只原样写出，不翻译、不叠加（提示符区域是铁律保护区）。
        """
        with self._mutex:
            if not self.line_buf:
                return
            if self.mode != "output" or self.in_alt_screen:
                return
            if time.monotonic() - self._last_feed < PARTIAL_FLUSH_IDLE:
                return
            line = bytes(self.line_buf)
            self.line_buf.clear()
            self.stats["lines"] += 1
            self.out.write_raw(line)

    # ------------------------------------------------------------------
    # 行输出：原文立即写出；译文即时内联或异步补写
    # ------------------------------------------------------------------
    def _emit_line(self, raw: bytes) -> None:
        plain = strip_for_translate(raw)
        # 兜底：即使 OSC 标记被 readline 吞掉，独立提示符行也要切回 prompt
        # 模式，否则紧随其后的命令回显会被当日志翻译（用户实测踩到过）。
        if plain and (PROMPT_ONLY_RE.match(plain) or PS2_ONLY_RE.match(plain)):
            self.stats["lines"] += 1
            self.out.write_raw(raw)
            self.mode = "prompt"
            return

        self.stats["lines"] += 1
        # 零延迟层：经典语料 / 自进化知识库 / 正则规则。知识库条目
        # 额外带教学提示（行尾有余量时跟在译文后，v2.7.0）。
        gloss, hint = "", ""
        entry = getattr(self.translator, "instant_entry", None)
        if callable(entry):
            gloss, hint = entry(plain) if plain else ("", "")
        else:
            gloss = self.translator.instant_gloss(plain) if plain else ""
        if gloss:
            self.stats["gloss"] += 1
            self.out.write_line(raw, gloss, hint)
            return

        # 铁律二：原文先立即写出，LLM 兜底译文之后异步补写。
        rec = self.out.write_line(raw, "")
        if (
            rec is not None
            and plain
            and not self.in_alt_screen
            and self.translator.has_fallback
        ):
            self._enqueue_gloss(rec, plain)

    def _enqueue_gloss(self, rec, plain: str) -> None:
        """译文任务入队：最新行优先，积压封顶后丢最旧的行。

        被丢的行早已滚出屏幕（记录链 maxlen=128 也会先把它们驱逐），
        翻译它们只会推迟用户看得见的行的译文（2026-12-12 实测教训）。
        """
        dropped = 0
        with self._gloss_lock:
            self._gloss_q.append((rec, plain))
            while len(self._gloss_q) > GLOSS_QUEUE_MAX:
                self._gloss_q.popleft()
                dropped += 1
        if dropped:
            self.stats["gloss_dropped"] += dropped
            dlog("GLOSS_QUEUE_DROP", dropped=dropped, kept=GLOSS_QUEUE_MAX)
        self._wake.set()

    def _gloss_worker(self) -> None:
        while True:
            item = None
            with self._gloss_lock:
                if self._gloss_q:
                    item = self._gloss_q.pop()  # 右端 = 最新行优先
            if item is None:
                if self._closing:
                    return
                self._wake.wait(timeout=0.5)
                self._wake.clear()
                continue
            rec, plain = item
            # 记录已驱逐出记录链：该行滚出屏幕已久，译文永远补不上，
            # 直接放弃，不浪费本地推理算力。
            if not self.out.is_tracked(rec):
                self.stats["gloss_dropped"] += 1
                continue
            hint = ""
            llm_used = False
            try:
                # 知识/语料可能刚被闲时深加工填上：再查一次零延迟层，
                # 命中就免一次 GPU 调用。
                entry = getattr(self.translator, "instant_entry", None)
                if callable(entry):
                    gloss, hint = entry(plain)
                if not gloss:
                    gloss = self.translator.blocking_translate(plain)
                    llm_used = bool(gloss)
            except Exception:
                gloss = ""
            if gloss:
                if llm_used:
                    # 自进化（v2.7.0）：LLM 译过的行记入 journal，
                    # 闲时深加工沉淀进知识库，下次零延迟。
                    try:
                        from . import knowledge as _knowledge

                        _knowledge.journal_append(
                            _knowledge.JOURNAL_DEFAULT, plain, gloss
                        )
                    except Exception:
                        pass
                self.out.queue_gloss(rec, gloss, hint)


def strip_for_translate(raw: bytes) -> str:
    """去掉 ANSI/OSC/控制字符，得到用于翻译的纯文本。"""
    import re

    text = raw.decode("utf-8", errors="replace")
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", text)
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return text.strip()
