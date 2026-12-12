"""临时复现脚本：真实时序（滚动 + 滞后译文）下 flush 是否静默失败。"""
import sys, time, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from term_log_cn.output import OutputManager
from term_log_cn.parser import OutputParser, PROMPT_MARKER
from term_log_cn.translator import LogTranslator

print("terminal_size fallback:", __import__("term_log_cn.width", fromlist=["x"]).terminal_size())


class FakeLLM:
    def translate_line(self, text):
        time.sleep(0.05)
        return "中文译：" + text[:20]


written = bytearray()


class Cap:
    def write(self, data):
        written.extend(data)

    def flush(self):
        pass


out = OutputManager(Cap(), overlay_enabled=True)

# 兜住 flush 异常，打印调用栈
orig_flush = OutputManager.flush_pending


def safe_flush(self):
    try:
        return orig_flush(self)
    except Exception:
        traceback.print_exc()
        raise


OutputManager.flush_pending = safe_flush

parser = OutputParser(out, LogTranslator(FakeLLM()))

parser.feed(b"\x1b[?2004h" + PROMPT_MARKER + b"aaa@V2:~$ ")
time.sleep(0.15)
parser.tick()
parser.feed(b"dmesg\r\n")
for i in range(60):
    parser.feed(f"\x1b[0;32m[{i:12.6f}] some kernel message {i} here\x1b[0m\r\n".encode())
parser.feed(b"\x1b[?2004h" + PROMPT_MARKER + b"aaa@V2:~$ ")

deadline = time.time() + 4
while time.time() < deadline:
    parser.tick()
    time.sleep(0.05)

data = bytes(written)
print("gloss-bytes count:", data.count("中文译".encode()))
recs = list(out._records)
pending = [r for r in recs if r.pending_gloss and not r.glossed]
glossed = [r for r in recs if r.glossed]
line_recs = [r for r in recs if r.kind == "line"]
print(f"records={len(recs)} line={len(line_recs)} glossed={len(glossed)} pending={len(pending)}")
print("cursor_row =", out.cursor_row)
for r in line_recs[-6:]:
    print(f"  anchor={r.anchor_row} glossed={r.glossed} pending={bool(r.pending_gloss)} gloss_ok={r.gloss_ok} plain={r.plain[:40]!r}")
