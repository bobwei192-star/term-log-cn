"""决定性实验 2：把 ~/termlogcn_capture.in（真实 PTY 原始字节）完整重放
进当前 OutputParser+OutputManager（真实 Strata），观察 flush 是否静默失败。"""
import sys, time, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from term_log_cn.output import OutputManager
from term_log_cn.parser import OutputParser
from term_log_cn.translator import LogTranslator
from term_log_cn.cloud import ChatCompletionsTranslator, load_cloud_config

CAP_IN = Path.home() / "termlogcn_capture.in"
data = CAP_IN.read_bytes()
print(f"capture bytes: {len(data)}")

cfg = load_cloud_config(False)
tr = ChatCompletionsTranslator(cfg)

written = bytearray()


class Cap:
    def write(self, b):
        written.extend(b)

    def flush(self):
        pass


out = OutputManager(Cap(), overlay_enabled=True)

# 兜住 flush 异常
orig_flush = OutputManager.flush_pending


def safe_flush(self):
    try:
        return orig_flush(self)
    except Exception:
        traceback.print_exc()
        raise


OutputManager.flush_pending = safe_flush

parser = OutputParser(out, LogTranslator(tr))

# 按 65536 字节块重放（模拟真实 PTY 读块）
t0 = time.time()
CHUNK = 65536
for i in range(0, len(data), CHUNK):
    parser.feed(data[i:i + CHUNK])
    parser.tick()

# 等译文陆续就绪并观察（压缩等待：最多 100 秒，期间 tick 循环）
deadline = time.time() + 100
while time.time() < deadline:
    parser.tick()
    time.sleep(0.05)
    recs = list(out._records)
    if recs and all(r.glossed for r in recs if r.kind == "line" and r.pending_gloss):
        # 全部就绪的处理完了（含放弃）
        if time.time() - t0 > 20:
            break

data_out = bytes(written)
recs = list(out._records)
line_recs = [r for r in recs if r.kind == "line"]
glossed = [r for r in line_recs if r.glossed]
pending = [r for r in line_recs if r.pending_gloss and not r.glossed]
print(f"elapsed={time.time()-t0:.0f}s line_recs={len(line_recs)} glossed={len(glossed)} pending={len(pending)}")
print("overlay bytes in output:", data_out.count(b"\x1b[38;5;245m"))
# 统计记录状态分布
from collections import Counter
c = Counter()
for r in line_recs:
    if r.breaks_chain:
        c["breaks"] += 1
    elif r.glossed:
        c["glossed"] += 1
    elif r.pending_gloss:
        c["pending"] += 1
    else:
        c["no_async"] += 1
print(c)
# 看看 pending 记录长什么样
for r in pending[:5]:
    print(f"  PEND anchor={r.anchor_row} breaks={r.breaks_chain} plain={r.plain[:50]!r}")
for r in glossed[:3]:
    print(f"  GLOS anchor={r.anchor_row} plain={r.plain[:50]!r}")
