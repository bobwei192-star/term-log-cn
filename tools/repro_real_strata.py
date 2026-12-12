"""决定性实验：真实 Strata 端点 + 真实 dmesg 文本 + 真实时序，抓 flush 异常。"""
import sys, time, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from term_log_cn.output import OutputManager
from term_log_cn.parser import OutputParser, PROMPT_MARKER
from term_log_cn.translator import LogTranslator
from term_log_cn.cloud import ChatCompletionsTranslator, load_cloud_config

cfg = load_cloud_config(False)
print("config:", cfg.base_url, cfg.model, "enabled=", cfg.enabled)

tr = ChatCompletionsTranslator(cfg)

written = bytearray()


class Cap:
    def write(self, data):
        written.extend(data)

    def flush(self):
        pass


out = OutputManager(Cap(), overlay_enabled=True)

orig_flush = OutputManager.flush_pending


def safe_flush(self):
    try:
        return orig_flush(self)
    except Exception:
        traceback.print_exc()
        raise


OutputManager.flush_pending = safe_flush

parser = OutputParser(out, LogTranslator(tr))

# 真实 dmesg 文本（用户实测截图/排障日志里的行）
REAL_LINES = [
    "[    0.000000] Linux version 7.0.0-44-generic (buildd@lcy02-amd64-033) (gcc)",
    "[    0.000000] Command line: BOOT_IMAGE=/boot/vmlinuz-7.0.0-44-generic",
    "[    0.000000] KERNEL supported cpus:",
    "[    0.000000]   Intel GenuineIntel",
    "[    0.000000]   AMD AuthenticAMD",
    "[    0.000000]   Hygon HygonGenuine",
    "[    0.000000] BIOS-provided physical RAM map:",
    "[    0.000000] BIOS-e820: [mem 0x00000000000a0000-0x00000000000bffff] usable",
    "[    0.000000] NX (Execute Disable) protection: active",
    "[    0.000000] APIC: Static calls initialized",
    "[    0.000000] efi: EFI v2.9 by American Megatrends",
    "[    0.000000] random: crng init done",
    "[    0.000000] secureboot: Secure boot disabled",
    "[    5.590341] amdgpu 0000:c5:00.0: detected ip block number 8 <vcn_v4_0_5>",
    "[    5.605273] Bluetooth: Core ver 2.22",
    "[    5.605293] NET: Registered PF_BLUETOOTH protocol family",
]

parser.feed(b"\x1b[?2004h" + PROMPT_MARKER + b"aaa@V2:~$ ")
time.sleep(0.15)
parser.tick()
parser.feed(b"dmesg\r\n")
for ln in REAL_LINES:
    parser.feed(f"\x1b[0;32m{ln}\x1b[0m\r\n".encode())
parser.feed(b"\x1b[?2004h" + PROMPT_MARKER + b"aaa@V2:~$ ")

t0 = time.time()
while time.time() - t0 < 180:
    parser.tick()
    time.sleep(0.05)
    data = bytes(written)
    if data.count(b"\x1b[38;5;245m") >= len(REAL_LINES):
        print(f"all glossed at {time.time()-t0:.1f}s")
        break

data = bytes(written)
recs = list(out._records)
pending = [r for r in recs if r.pending_gloss and not r.glossed]
glossed = [r for r in recs if r.glossed]
print(f"gloss-bytes={data.count('译'.encode())} line_recs={sum(1 for r in recs if r.kind=='line')} glossed={len(glossed)} pending={len(pending)}")
for r in recs:
    if r.kind == "line":
        st = "GLOSS" if r.glossed else ("PEND" if r.pending_gloss else "none")
        print(f"  {st} anchor={r.anchor_row} plain={r.plain[:50]!r}")
