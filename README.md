# term-log-cn

Transparent, line-by-line Chinese translation for terminal output — **without changing a single byte of the original log**.

Open a terminal, type `cat` / `grep` / `dmesg` / `journalctl` as usual, and every output line gets a Chinese gloss appended at the end of that same physical line. No copy-paste, no command prefix, no extra keystrokes.

> 中文版说明见下方 [中文说明](#中文说明)。

## The invariant

This project has one non-negotiable rule:

**The original log must display exactly as it does without the tool.** No truncation, no ellipsis, no reflow, no re-coloring, no extra lines.

How that is guaranteed:

- `OutputManager.write_line()` emits the raw text and its gloss in a **single write**: raw bytes first (unchanged), then a space, a light-gray Chinese gloss, and an attribute reset — all before the newline. The cursor only ever moves forward.
- **No cursor save/restore or cursor-up sequences** (`\x1b7`/`\x1b8`/`\x1b[NA`) are used at all. The previous design painted the raw line first and jumped the cursor back to add the gloss; in a real shell this corrupted the cursor and leaked Chinese text onto the command line (reproduced as `份额为: command not found`). That approach has been removed.
- Position comes from a **deterministic column grid**: the gloss starts one column after the text on the final physical line and is truncated to the remaining columns. If that line is full, the gloss is skipped entirely.
- ANSI colors in the original are preserved byte for byte. There is no fake alpha channel; the gloss uses a light gray-white (`256-color 245`), which reads well on dark red / purple terminals.
- Prompt and command-echo bytes are passed through verbatim (still visible) but are never translated. A generated `--rcfile` re-asserts the prompt marker last so Debian's default `.bashrc` cannot overwrite it.

Non-TTY output (pipes, redirection) disables the gloss completely, so piped bytes are identical to the input.

## Install

Requires Python 3.10+, Linux/macOS with a POSIX shell.

```bash
python3 -m pip install -e .
```

Then either start the wrapper manually:

```bash
term-log-cn          # or: python3 term_log_cn.py
```

…or make it automatic for every new terminal:

```bash
./install.sh         # appends a guarded block to ~/.bashrc
./install.sh --dry-run
./install.sh --uninstall
```

> The installer writes to **the `~/.bashrc` of the machine where you run it**.
> Run it on the same machine/WSL where you want translation, from the cloned
> project directory. Installing here and testing in a different machine (or a
> different container) will not work.

After installing, just open a **new** terminal (or `source ~/.bashrc`). The
injection uses `exec` with a `TERMLOGCN=1` guard so the wrapped shell does not
recurse. To confirm it is active:

```bash
python3 tools/diagnose.py     # should report TERMLOGCN=1 and injection present
```

Temporary controls:

```bash
touch ~/.term_log_cn_off   # disable auto-injection (new terminals show plain output)
rm   ~/.term_log_cn_off    # re-enable
```

## Usage

Inside the wrapped shell, run commands normally:

```bash
dmesg | tail -50
cat /var/log/kern.log
journalctl -f
grep -i usb /var/log/syslog
```

For piping/testing (no overlay, original bytes only):

```bash
cat sample_dmesg.log | python3 term_log_cn.py --stdin
```

## Translation sources

1. **Local rules** — USB / HID / hub / audit / AppArmor / workqueue / overlayfs / git errors, instant and offline. Matched glosses are spliced inline in the same write as the raw line.
2. **External fallback** — for unrecognized lines, an OpenAI Chat Completions compatible endpoint is called **asynchronously** in a background worker. This can be Volcengine Ark or a local model (Gufo / Strata on `127.0.0.1:8080/v1`).
3. **No backend configured** — a local glossary does rough word-level translation; nothing leaves the machine.

> **Design guarantee (iron rules, see `target.md`):** raw output is emitted the instant it arrives — speed and form identical to a plain terminal. Async fallback glosses are appended to the same line afterwards via a *gated cursor move*; if any safety condition fails (layout chain broken, terminal resized, line scrolled off screen, gloss doesn't fit) the gloss is silently dropped and the original output is never touched. Partial lines without a newline (e.g. sudo's `Password:` prompt) are flushed as-is after 120 ms and are never translated.

### Use a local Qwen model (recommended for offline use)

This project deliberately supports only two local inference engines: **Gufo** and **Strata**. Both expose an OpenAI-compatible API on `http://127.0.0.1:8080/v1`. Do not use llama.cpp, Ollama or vLLM for this integration.

### Gufo (AMD Strix Halo / gfx1151)

Gufo has first-class Qwen4-35B-A3B support (Q4 and Q8) with DFlash2 speculative decoding. Using the Podman helper from the Gufo quickstart:

```sh
gufo() {
  podman run --rm -it --network host \
    --userns=keep-id:uid=1000,gid=1000 --group-add keep-groups \
    --device /dev/kfd --device /dev/dri --device /dev/accel/accel0 \
    --ulimit memlock=-1 \
    -v ./models:/models:ro \
    -v gufo-extensions:/home/gufo/.local/share/gufo/extensions \
    ghcr.io/gufo-org/toolboxes/gufo-runtime:latest gufo "$@"
}

gufo model install qwen4-35b-a3b-q4     # or -q8; prints model + drafter paths

gufo serve llm --model qwen4-35b-a3b-q4 \
  --speculative dflash2 --dflash-model <drafter path printed by install>
```

The quickstart uses host networking, so the OpenAI endpoint is `http://localhost:8080/v1`. If GPU setup fails, run `gufo diagnose` first.

### Strata (consumer GPUs incl. Strix Halo)

Strata ships Qwen4-35B-A3B packs (Compact / Balanced / Ultra) and accepts existing GGUF files. Install the terminal app and launch interactively:

```sh
curl -fsSL --connect-timeout 15 --max-time 120 \
  https://github.com/Niko1221/Strata/releases/latest/download/install.sh -o install.sh && sh install.sh

strata launch                 # choose Qwen4-35B-A3B in the model screen
# or, with files you already downloaded:
strata launch --model-path /path/to/Qwen4-35B-A3B --no-tui
strata launch --show-key      # if Strata generated an API key
```

Default endpoint is `http://127.0.0.1:8080`. `strata connect` prints ready-made client configs.

Then write `~/.termlogcn.json` (created once, read by the auto-injected shell):

```json
{
  "base_url": "http://127.0.0.1:8080/v1",
  "model": "qwen4-35b-a3b-q4",
  "local": true,
  "timeout": 30,
  "max_tokens": 128
}
```

For Gufo use the `--served-model-name` value (or `qwen4-35b-a3b-q4` when installed by `gufo model install`). For Strata use the model name reported by `/v1/models`. If Strata generated an API key, add `"api_key": "..."` from `strata launch --show-key`. For a remote model, add `"api_key": "..."`.

Environment variables override the file and are useful for one-off tests:

```bash
export TERMLOGCN_BASE_URL='http://127.0.0.1:8080/v1'
export TERMLOGCN_MODEL='qwen4-35b-a3b-q4'
export TERMLOGCN_LOCAL=1
export TERMLOGCN_TIMEOUT=30
```

Probe the endpoint before opening a real terminal:

```bash
python3 tools/check_local_llm.py
```

The banner on a new terminal should show:
`[term-log-cn 2.4.0] active | overlay=on | fallback=ChatCompletionsTranslator`.

Disable the external backend entirely: `python3 term_log_cn.py --no-cloud`.

The translator is a pluggable `Translator` protocol (`translate_line(text) -> str`), so other backends can be injected without touching the output path.

## Local testing with a mock LLM

No API key or network needed. A built-in `MockTranslator` implements the same
`Translator` protocol as the cloud client, so the exact same fallback path
(local rule miss → translator → `write_line` splice) is exercised; it just
returns deterministic Chinese with a `【mock】` prefix so you can tell those
lines came from the fallback rather than local rules.

```bash
# Wrap a shell with the mock backend, then type commands as usual:
python3 term_log_cn.py --mock-llm
#   > cat sample_dmesg.log        # known lines -> local rules (instant)
#   > echo "connection failed"    # unknown line -> 【mock】连接 失败

# Or enable it via env (works with the .bashrc auto-injection too):
export TERMLOGCN_MOCK_LLM=1
export TERMLOGCN_MOCK_DELAY=0.2   # optional: simulate network latency
```

End-to-end smoke test (auto-selects real PTY if `/dev/ptmx` exists, otherwise
feeds a simulated stream through the real parser/renderer/fallback code):

```bash
python3 tools/local_smoke_test.py
```

It asserts: gloss spliced inline, original lines byte-for-byte intact,
`【mock】` fallback triggered, and no cursor-jump sequences.

Bug-regression check (deterministic, no PTY needed):

```bash
python3 tools/reproduce_bugs.py   # verifies both the cursor-jump and PS1-marker fixes
```

## Project layout

```
src/term_log_cn/
  width.py       column grid, wrapping, truncation, overlay position (core invariant)
  rules.py       local translation rules and glossary
  output.py      write_line (single output path: raw + inline gloss, no cursor jumps)
  cloud.py       Translator protocol, Ark client
  mock.py        offline MockTranslator for local testing
  parser.py      PTY stream parsing, prompt/alt-screen handling
  shell.py       PTY wrapper and stdin mode
  cli.py         argparse entry
  translator.py  coordinator (local -> cloud/mock fallback)
  __main__.py    python -m term_log_cn
term_log_cn.py   compatibility shim for direct invocation
tests/           unittest suite (32 tests)
tools/local_smoke_test.py  end-to-end smoke test (real PTY or simulated stream)
install.sh       .bashrc auto-injection / uninstall / dry-run
右侧悬浮翻译_demo.html  browser animation of the visual behavior
```

Run tests:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 tools/local_smoke_test.py
```

## Relationship to similar projects

Searched GitHub (2026-12) — no project matches this exact combination of **PTY wrapping + original bytes untouched + inline end-of-line overlay + zero-interaction activation**:

- [`ohsawa0515/yaku`](https://github.com/ohsawa0515/yaku) — offline command-output translator, used as `cmd | yaku`; it rewrites/reformats output and prints translation below the original. Not a terminal wrapper.
- [`boqijiang1/SnapTrans`](https://github.com/boqijiang1/SnapTrans) — Windows box-select + OCR + GLM in-place overlay; requires manual selection and works on screenshots, not the live output stream.
- [`daviddwlee84/translate`](https://github.com/daviddwlee84/translate) — Go CLI/TUI translator with `--bilingual` pipe view; still a separate tool you invoke, and translation appears on the following line.

This project's differentiator is that it operates at the PTY layer, so the user's normal workflow never changes and the original log is provably byte-identical.

## Known limits

- Literal translation only — no root-cause analysis or fix suggestions.
- Full-screen programs (`top`, `htop`, `vim`) are passed through untouched (alt-screen detection).
- Terminals have no true alpha; the gloss is a light-color approximation.
- Cloud results for lines that have scrolled off-screen are dropped (log itself is unaffected).
- Local rules cover common kernel/service logs; unknown lines depend on the cloud backend or glossary.

## License

MIT — see [LICENSE](LICENSE).

---

## 中文说明

- **核心原则**：原始日志显示在使用工具前后必须一模一样。中文续在同一物理行末尾，放不下就截断，占满整行就不显示。
- **打开终端即生效**：`./install.sh` 会在 `~/.bashrc` 追加带 `TERMLOGCN=1` 防递归守卫的注入块；想临时恢复纯净终端，`touch ~/.term_log_cn_off`，删掉该文件即恢复；`./install.sh --uninstall` 完全卸载。
- **本地测试**：`python3 term_log_cn.py --mock-llm` 启动包装 shell，无需 API key；本地规则未命中的行会异步显示带 `【mock】` 前缀的译文。`python3 tools/local_smoke_test.py` 做端到端验证。`python3 tools/diagnose.py` 自检“为什么没翻译”。
- **装错机器是最常见原因**：`./install.sh` 写进的是【运行它的那台机器】的 `~/.bashrc`。在 A 机器/容器安装、到 B 机器/WSL 测试不会生效。先 `python3 tools/diagnose.py` 看 `TERMLOGCN` 和注入块两项。
- **验证**：32 项单测覆盖列网格不重叠、原文逐字不变、折行/截断、提示符跳过、规则翻译、mock 兜底；`--stdin` 管道输出与输入 `diff` 完全一致。
- 动画 Demo：`右侧悬浮翻译_demo.html`，底部有实时列校验日志，可一键关闭叠加核对原文。
