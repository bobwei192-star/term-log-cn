"""输出管理：原文唯一出口 + 译文行内拼接（同步）与行尾补写（异步）。

设计原则（target.md 铁律）：
    1. 原文的输出速度与形式必须与未安装本工具时完全一致；任何译文
       都不得阻塞原文（铁律一）。
    2. 本地规则译文零延迟，在写原文的同一次 write 里内联拼接。
    3. LLM 兜底译文异步：原文先立即写出，译文就绪后通过受安全门约束的
       光标回移追加到原文行尾；任一安全门条件不满足就跳过，绝不出错
       （铁律二）。

安全门（flush_pending 内全部强制执行）：
    - 确定性记录链完整：每一次写入都记录（序号、行高、是否以换行结尾、
      列宽、是否含未知控制序列），只有从最新记录开始连续、全部以换行
      结尾、列宽未变的记录段才允许回移；
    - 目标行在屏幕可见范围内（回移总行数 < 屏幕行数）；
    - 译文只写进行尾剩余空白列，放不下整个跳过；
    - 全程持有输出锁，光标最终精确回到起点；写出的字节不改变任何
      已记录行的行高（不新增行、不换行）。

write_raw() 用于提示符/回显/全屏程序的直通，纯字节原样输出。
非 TTY（overlay_enabled=False）时所有叠加全部关闭，输出逐字一致。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

from .debug import log as dlog
from .width import (
    OverlayPosition,
    compute_overlay_position,
    display_width,
    terminal_size,
    truncate_for_terminal,
)

OVERLAY_SGR = b"\x1b[38;5;245m"  # 淡灰白，适合暗红/深色终端，模拟半透明
RESET_SGR = b"\x1b[0m"            # 恢复默认字符属性
HINT_SEP = " ｜ "                  # 译文与教学提示的分隔符（知识库条目用）

# 兼容旧名称：draw_overlay/DECSC/DECRC 已不再用于光标回跳，仅保留符号。
DECSC = b""  # 已废弃：不再保存光标
DECRC = b""  # 已废弃：不再恢复光标

# 旧的 LineInfo 名称保留为别名，方便从单体脚本迁移。
LineInfo = OverlayPosition

# 异步补写用的光标移动序列（仅在安全门内使用）：
CUU = lambda n: f"\x1b[{n}A".encode()   # 光标上移 n 行
CUD = lambda n: f"\x1b[{n}B".encode()   # 光标下移 n 行
CHA = lambda col: f"\x1b[{col}G".encode()  # 光标绝对列移动
# DECTCEM：补写瞬间隐藏/恢复可见光标（2026-12-12 用户实测：补写时光标
# 上移-写-移回，可见光标狂跳，“鼠标闪烁”）。与移动序列在同一次 write
# 里原子输出，中途不被打断，写完立即恢复。
CURSOR_HIDE = b"\x1b[?25l"
CURSOR_SHOW = b"\x1b[?25h"


@dataclass
class _Record:
    """一次写入的确定性记录，供异步译文安全门回放布局。"""

    kind: str                 # "line"（write_line）| "raw"（write_raw）
    seq_pre: int              # 写入前的输出序号
    seq_post: int             # 写入后的输出序号
    eol: bool                 # 是否以换行结尾
    breaks_chain: bool        # 布局不可推算（行中裸 \r / 游标类 CSI）
    plain: str                # 可见文本（用于列宽计算）
    body: bytes               # 去掉结尾换行符的原始字节
    cols: int                 # 写入时的终端列宽
    height: int               # 占用的物理行数
    anchor_row: int | None = None  # 本记录最后一物理行的绝对行号（0 起）
    gloss_ok: bool = True     # 行内 SGR 已闭合，可以安全写译文
    pending_gloss: str | None = None   # 等待补写的异步译文
    pending_hint: str | None = None    # 等待补写的教学提示（知识库条目）
    glossed: bool = False     # 译文已写出（含内联同步译文）
    abandoned: bool = False   # 永远补不上（已滚出屏幕）——放弃，停止重试


class OutputManager:
    def __init__(self, stream, overlay_enabled: bool):
        self.stream = stream
        self.overlay_enabled = overlay_enabled
        self.lock = threading.RLock()
        self.cursor_row = 0
        self.cursor_col = 1   # 光标当前列（1 起）；补写译文后精确恢复
        self._seq = 0
        self._records: deque[_Record] = deque(maxlen=128)
        # 异步译文成功补写时的回调（parser 用来更新统计）。
        self.on_async_gloss = None
        # 记录链驱逐后的孤儿译文丢弃计数（诊断用）。
        self.dropped_orphans = 0
        # 抓包文件句柄（TERMLOGCN_CAPTURE 时由 shell.py 注入）。
        self.capture_file = None

    # ------------------------------------------------------------------
    # 基础写入
    # ------------------------------------------------------------------
    def _write(self, data: bytes) -> None:
        if data:
            self.stream.write(data)
            self.stream.flush()
            if self.capture_file is not None:
                try:
                    self.capture_file.write(data)
                    self.capture_file.flush()
                except Exception:
                    pass

    @staticmethod
    def _row_unsafe(data: bytes) -> bool:
        """真正破坏【绝对行号】推算的序列（断链）：光标移动/清除类 CSI。

        v2.7.0 修正：裸 \\r 不改行号，不再断链——它只让"列"不可推算
        （见 _col_unsafe）。旧版把两者混为一谈，导致命令回显重绘
        （\\r\\x1b[A\\x1b[C…）与提示符记录之间的所有译文永远补不上。
        """
        import re

        normalized = data.replace(b"\r\n", b"\n")
        # 私有模式开/关（?2004h/l 等）后紧跟的 \r 是 bash 的重绘协议
        # 动作：此时光标必在列 0，回车是空操作。
        normalized = re.sub(rb"((?:\x1b\[\?[0-9;]+[hl])+)\r", rb"\1", normalized)
        cleaned = normalized.replace(b"\x1b]1337;TERMLOGCN-PROMPT\x07", b"")
        cleaned = cleaned.replace(b"\x1b]1337;TERMLOGCN-CONT\x07", b"")
        # 私有模式开/关（bracketed paste ?2004h/l 等）只切换终端模式，
        # 不移动光标、不改布局 → 安全（bash 5.2 每次显示提示符都发）。
        cleaned = re.sub(rb"\x1b\[\?[0-9;]+[hl]", b"", cleaned)
        # SGR（m 结尾）不改布局，允许；其余 CSI 一律视为移动/清除类。
        for m in re.finditer(rb"\x1b\[([0-?]*[ -/]*)([@-~])", cleaned):
            if m.group(2) != b"m":
                return True
        return False

    @staticmethod
    def _col_unsafe(data: bytes) -> bool:
        """【列】不可推算（本行没有译文资格），但不影响行号与链条。

        典型：行中裸 \\r（进度条重绘）——最终列位未知，译文追加位置
        无法保证；但行号不受影响，链条上更旧的行仍然可补写。
        """
        import re

        normalized = data.replace(b"\r\n", b"\n")
        normalized = re.sub(rb"((?:\x1b\[\?[0-9;]+[hl])+)\r", rb"\1", normalized)
        return b"\r" in normalized

    @staticmethod
    def _sgr_closed(body: bytes) -> bool:
        """行内 SGR 颜色是否自闭合（行尾回到默认属性）。

        有些程序（如 dmesg --color=always）每行独立开关颜色；这种行可以
        安全写译文——译文结尾的 \\x1b[0m 无副作用。
        但如果颜色是跨行延续的（行首开色、行尾不关），译文的 reset 会把
        延续状态截断，之后所有行都丢色（用户实测 dmesg 蓝色丢失）。
        这种行一律不写译文：铁律一（原生显示绝不变样）优先。
        """
        import re as _re

        closed = True
        for m in _re.finditer(rb"\x1b\[([0-?]*)([m])", body):
            params = m.group(1).decode("ascii", errors="replace")
            for p in params.split(";"):
                p = p or "0"
                try:
                    n = int(p)
                except ValueError:
                    continue
                if n == 0:            # 全重置
                    closed = True
                elif n in (22, 23, 24, 27, 28, 29):
                    pass              # 关闭属性，不动颜色
                elif n == 39 or n == 49:   # 前/背景恢复默认
                    closed = True
                elif 30 <= n <= 37 or 90 <= n <= 97 or n in (38, 48):
                    closed = False    # 设置了颜色，未重置
        return closed

    def _record_for_raw(self, data: bytes) -> _Record:
        unsafe = self._row_unsafe(data)
        try:
            cols, _ = terminal_size()
        except Exception:
            cols = 80
        eol = data.endswith(b"\n")
        if unsafe:
            # 布局不可推算：行数用最保守的近似（按裸换行计数），
            # 光标列回 1。锚点未知 → 本记录及其更旧的行拿不到译文。
            plain = ""
            anchor = None
            rows_adv = data.count(b"\n")
            self.cursor_row += rows_adv
            self.cursor_col = 1
        else:
            # 结尾换行由 eol 参数表达，不能留在 visible 里被数两次
            # （2026-12-12 教训：数两次导致所有行号整体偏移，译文错行）。
            core = data[:-1] if eol else data
            plain = strip_visible(core.decode("utf-8", errors="replace"))
            rows_adv, anchor = self._advance_rows(plain, cols, eol)
        return _Record(
            kind="raw",
            seq_pre=self._seq,
            seq_post=self._seq + 1,
            eol=eol,
            # 只有真正不可推算的布局才断链；提示符（无换行）与命令回显
            # （\r\n）都是可推算的，只是占据行数——它们不能阻断异步译文。
            breaks_chain=unsafe,
            plain=plain,
            body=data[:-1] if eol else bytes(data),
            cols=cols,
            height=max(1, rows_adv),
            anchor_row=anchor,
        )

    def _advance_rows(
        self, visible: str, cols: int, eol: bool
    ) -> tuple[int, int | None]:
        """推算一段可见文本占用的物理行数与最后一物理行的绝对行号。

        关键不变量（2026-12-12 实测教训）：连续的部分行（无换行）共享
        同一物理行——\\x1b[?2004h 残留 + 提示符文本都写在不换行的同一行，
        绝不能按记录数累加行高，否则译文全部写错行。

        visible: 含 \\n 的可见文本（\\r 等控制符已去除，结尾换行已剥离）。
        返回 (rows_advanced, anchor_row)；同时更新 self.cursor_row/col。
        """
        row, col = self.cursor_row, self.cursor_col
        anchor: int | None = None
        segs = visible.split("\n")
        for i, seg in enumerate(segs):
            if i > 0:
                col = 1  # 前一段以换行结束，光标在下行行首
            w = display_width(seg)
            if w == 0:
                if i < len(segs) - 1:
                    anchor = row  # 空行本身
                    row += 1
                    col = 1
                continue
            total = (col - 1) + w
            used = -(-total // cols)  # ceil
            anchor = row + used - 1
            if i < len(segs) - 1:
                row += used
                col = 1
            else:
                off = total - 1
                row += off // cols
                col = (off % cols) + 1
        if eol:
            if anchor is None:
                anchor = row
            row += 1
            col = 1
        rows_adv = row - self.cursor_row
        self.cursor_row, self.cursor_col = row, col
        return rows_adv, anchor

    def write_raw(self, data: bytes) -> None:
        """纯原文输出：逐字写出，不做任何加工（提示符/回显/全屏直通）。"""
        if not data:
            return
        with self.lock:
            rec = self._record_for_raw(data)
            self._write(data)
            self._seq += 1
            self._records.append(rec)

    def make_line_info(self, text: str) -> OverlayPosition:
        cols, _ = terminal_size()
        return compute_overlay_position(text, self.cursor_row, cols)

    def write_line(
        self, raw: bytes, translation: str = "", hint: str = ""
    ) -> _Record | None:
        """原文逐字不变地写出；若有【即时】译文且行尾有空间，同行末尾淡色追加。

        关键：原文与译文在同一次 write 中输出。
        - 原文部分（含其 ANSI 颜色序列）原样保留，位置和颜色都不变。
        - 译文只占用原文最后一个物理行末尾的空白列；空间不足则完全不写译文。
        - hint（教学提示）跟在译文之后（分隔符 ｜），同样受剩余列约束，
          放不下自动截断/丢弃，绝不换行。
        - 返回本次写入的记录（供异步译文安全门使用）；无记录场景返回 None。
        """
        if not raw:
            return None
        if not self.overlay_enabled:
            self.write_raw(raw)
            return None

        # 拆出换行符：译文必须插在换行符之前，才是“同一行末尾”。
        if raw.endswith(b"\r\n"):
            body, eol = raw[:-2], b"\r\n"
        elif raw.endswith(b"\n"):
            body, eol = raw[:-1], b"\n"
        elif raw.endswith(b"\r"):
            body, eol = raw[:-1], b"\r"
        else:
            body, eol = raw, b""

        # 用可见文本计算最后一个物理行的占用列（不含 ANSI 序列）。
        plain = body.decode("utf-8", errors="replace")
        visible = strip_visible(plain)
        cols, _ = terminal_size()
        last_seg = visible.rsplit("\n", 1)[-1]
        width = display_width(last_seg)

        # 颜色安全：行内 SGR 未闭合（跨行延续色）的行绝不写译文，
        # 否则译文的 reset 会截断延续状态，之后所有行丢色。
        # 列安全：行中裸 \r（进度条）列位不可推算，本行无译文资格。
        gloss_ok = self._sgr_closed(body) and not self._col_unsafe(body)
        if not gloss_ok:
            translation = ""

        overlay = b""
        if translation and width > 0:
            overlay = self._overlay_bytes(width, translation, cols, hint)

        with self.lock:
            rows_adv, anchor = self._advance_rows(visible, cols, bool(eol))
            # 断链只看真正的行号破坏者（光标移动/清除类 CSI，v2.7.0）；
            # 行尾 \r\n 是 PTY ONLCR 正常产物，行中裸 \r 只影响本行列位
            # （gloss_ok 已处理），都不再断链。
            breaks = self._row_unsafe(body)
            rec = _Record(
                kind="line",
                seq_pre=self._seq,
                seq_post=self._seq + 1,
                eol=bool(eol),
                # 只看正文里的 \r（行中 CR 才会破坏布局推算）；
                # 行尾 \r\n 是 PTY ONLCR 的正常产物，不能误判为断链，
                # 否则所有真实终端的行都永远补不上异步译文。
                breaks_chain=breaks,
                plain=visible,
                body=body,
                cols=cols,
                height=max(1, rows_adv),
                anchor_row=None if breaks else anchor,
                gloss_ok=gloss_ok,
                pending_gloss=None,
                glossed=bool(translation),  # 只有内联写了译文的行才视为已完成
            )
            self._write(body + overlay + eol)
            self._seq += 1
            self._records.append(rec)
            return rec

    # ------------------------------------------------------------------
    # 异步译文安全门补写
    # ------------------------------------------------------------------
    @staticmethod
    def _overlay_bytes(
        width: int, translation: str, cols: int, hint: str = ""
    ) -> bytes:
        if width <= 0 or cols <= 0:
            return b""
        last_used = width % cols
        if last_used == 0:
            last_used = cols  # 末行刚好占满，无空白
        start_col = last_used + 2          # 原文末尾留 1 列间隙
        available = cols - start_col       # 右侧留 1 列边距
        if available < 2:
            return b""
        # 教学提示（知识库条目）：跟在译文后（分隔符 ｜）。整段放不下
        # 时提示【整体丢弃】只显示译文——截断的教学提示是半个句子，
        # 只会让读者困惑；译文本身仍按剩余列截断。
        from .width import display_width

        text = translation
        if hint:
            combined = translation + HINT_SEP + hint
            if display_width(combined) <= available:
                text = combined
        rendered = truncate_for_terminal(text, available)
        if not rendered:
            return b""
        return b" " + OVERLAY_SGR + rendered.encode("utf-8") + RESET_SGR

    def is_tracked(self, record: "_Record") -> bool:
        """记录是否仍在确定性记录链窗口内（未被 128 条上限驱逐）。

        记录一旦驱逐，其目标行早已滚出屏幕，译文永远补不上——调用方
        应当放弃翻译/补写，不浪费本地推理算力。
        """
        with self.lock:
            return any(r is record for r in self._records)

    def queue_gloss(self, record: _Record, gloss: str, hint: str = "") -> None:
        """异步译文就绪：登记后立即尝试一次安全门补写。"""
        if not gloss or record is None:
            return
        with self.lock:
            if not self.is_tracked(record):
                # 孤儿记录：该行早已滚出屏幕并被记录链驱逐。
                self.dropped_orphans += 1
                dlog("GLOSS_ORPHAN_SKIP", plain=(record.plain or "")[:40])
                return
            if record.gloss_ok and record.pending_gloss is None and not record.glossed:
                record.pending_gloss = gloss
                record.pending_hint = hint or None
                dlog("GLOSS_READY", plain=record.plain[:60], gloss=gloss[:40])
            self.flush_pending()

    def flush_pending(self) -> int:
        """在安全门约束下，把已就绪的异步译文补写到各自原文行尾。

        返回本次成功补写的条数。任何条件不满足就跳过/停止，绝不出错。

        关键设计（2026-12-12 重构为绝对行号模型）：
        - 每条记录写入时就记录了它最后一物理行的**绝对行号**（anchor_row），
          补写时按 up = cursor_row - anchor_row 一次移动到位，不再累加
          行高——连续部分行共享一行、折行行高都由统一模型处理。
        - 链条上允许出现"安全但非日志行"的记录（提示符部分行、命令回显
          \r\n）——旧版把 dmesg 结束后的新提示符当断链点，导致 LLM 译文
          在真实终端永远补不上。
        - 上移/下移量为 0 时绝不发 CUU/CUD 序列——真实终端按 ECMA-48 把
          参数 0 当默认值 1，模拟器却当 0，两者不一致曾导致译文全部写到
          错误行。
        """
        with self.lock:
            if not self.overlay_enabled or not self._records:
                return 0
            try:
                cols, rows = terminal_size()
            except Exception:
                return 0

            # 0) 一次性放弃永远不可见的待补译文：锚点行已滚出屏幕顶部的
            #    记录（大转储旧行）永远补不上，不放弃就会随每次 flush
            #    无限重试并刷 SKIP 日志（2026-12-12 实测 pending=23 卡死）。
            top_row = self.cursor_row - rows + 1
            for rec in self._records:
                if (
                    rec.pending_gloss
                    and not rec.glossed
                    and rec.anchor_row is not None
                    and rec.anchor_row < top_row
                ):
                    rec.abandoned = True  # 放弃（退出重试队列，停止刷日志）

            # 1) 从最新记录往前找补写目标：布局可推算、列宽一致、
            #    绝对锚点行在屏幕可见范围内。
            targets: list[tuple[_Record, int]] = []
            prev: _Record | None = None
            blocked = None
            for rec in reversed(self._records):
                if prev is not None and rec.seq_post != prev.seq_pre:
                    blocked = "seq_gap"
                    break
                if rec.breaks_chain:
                    blocked = "layout_unknown"
                    break  # 布局不可推算（行中裸 \r / 游标类 CSI）
                if rec.cols != cols:
                    blocked = "cols_changed"
                    break
                if (
                    rec.kind == "line"
                    and rec.eol
                    and rec.gloss_ok
                    and rec.pending_gloss
                    and not rec.glossed
                    and not rec.abandoned
                ):
                    if rec.anchor_row is None:
                        blocked = "no_anchor"
                        break
                    up = self.cursor_row - rec.anchor_row
                    if up < 0:
                        blocked = "row_below_cursor"
                        break
                    if up + 1 >= rows:
                        blocked = "offscreen"
                        break  # 目标行已滚出屏幕，更旧的只会更远
                    # 存绝对目标行号（不是距光标的距离），循环里直接按
                    # 行差移动，避免两种语义混用出错。
                    targets.append((rec, rec.anchor_row))
                prev = rec

            if not targets:
                pending = sum(
                    1
                    for r in self._records
                    if r.pending_gloss and not r.glossed and not r.abandoned
                )
                now = time.monotonic()
                if pending and now - getattr(self, "_last_skip_log", 0.0) > 2.0:
                    self._last_skip_log = now
                    dlog(
                        "GLOSS_FLUSH_SKIP",
                        reason=blocked or "no_target",
                        pending=pending,
                    )
                return 0

            # 2) 从最旧（最靠上）的目标开始写，按绝对行差移动光标。
            #    隐藏光标 → 移动/写译文 → 恢复光标，同一次 write 原子完成，
            #    消除补写时的可见光标跳动（用户实测“鼠标闪烁”）。
            targets.reverse()
            out = bytearray()
            out += CURSOR_HIDE
            cur_row = self.cursor_row
            done = 0
            for rec, target_row in targets:
                delta = cur_row - target_row
                if delta > 0:
                    out += CUU(delta)
                elif delta < 0:
                    out += CUD(-delta)
                width = display_width(rec.plain.rsplit("\n", 1)[-1])
                overlay = self._overlay_bytes(
                    width, rec.pending_gloss, cols, rec.pending_hint or ""
                )
                if overlay:
                    out += CHA(width % cols + 2)
                    out += overlay
                    rec.glossed = True
                    done += 1
                    if self.on_async_gloss:
                        try:
                            self.on_async_gloss()
                        except Exception:
                            pass
                else:
                    rec.glossed = True  # 行尾放不下：放弃，不再重试
                cur_row = target_row
            if not done:
                return 0
            # 3) 光标精确回到起点：行按差值恢复，列用 CHA（提示符后
            #    光标停在行中，不能简单回列 1）。
            delta = cur_row - self.cursor_row
            if delta > 0:
                out += CUU(delta)
            elif delta < 0:
                out += CUD(-delta)
            out += CHA(max(1, min(self.cursor_col, cols)))
            out += CURSOR_SHOW
            self._write(bytes(out))
            dlog("GLOSS_FLUSH", done=done, rows_moved=self.cursor_row - targets[0][1])
            return done

    def draw_overlay(self, text: str, info: OverlayPosition, immediate: bool = True) -> None:
        """已废弃：无门控的光标回跳叠加永久移除。

        保留此方法只为兼容旧调用；现在它不输出任何字节。
        即时译文请用 write_line()；异步译文走 queue_gloss()/flush_pending()。
        """
        return


def strip_visible(text: str) -> str:
    """去掉可见文本里的 ANSI/OSC/控制字符，用于显示宽度计算。"""
    import re

    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", text)
    text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", text)  # 保留 \n
    return text
