# Changelog

All notable changes to this project are documented here.

## [2.7.0] - 2026-12-13

### Added — self-evolution mechanism (user-defined idle-time learning)
- **Journal**: every LLM-translated log line recorded to
  `~/.termlogcn_journal.jsonl` (2 MB cap, oldest half trimmed).
- **Idle-time enrich worker** (`knowledge.py`): when the terminal is silent
  (parser `tick()` idle detection: no input > 4 s AND gloss queue empty),
  journal lines are re-translated with a "technical translation + teaching
  hint" prompt and stored into the knowledge base
  `~/.termlogcn_knowledge.json`. Variable-heavy lines (≥3 variable tokens)
  are skipped; failures never retry.
- **Knowledge hit display**: stored lines next time appear instantly
  (zero latency, zero GPU) with the technical gloss; when line tail has
  room, a hint is appended after the gloss (`｜` separator, dim SGR).
  Hint is dropped **whole** when it does not fit — never truncated
  mid-sentence.
- **Display contract**: hint on same line, never a new line, never
  covering the original text (iron rule 1).
- `TERMLOGCN_NO_LEARN=1` disables learning; knowledge lookup itself is
  always on (in-memory dict, zero cost).

### Fixed — post-command glosses never appeared (real PTY, v2.7.0)
- **bash prefix poisoning**: bash sends `\x1b[?2004l\r` before every
  command output; it got glued into the first output line's raw bytes →
  bare `\r` mid-line → chain broken, anchor lost → first output line's
  gloss never flushed. Parser now writes the prefix verbatim but keeps
  the log line as its own record.
- **Two-level layout safety**: bare `\r` does not change rows — it only
  makes the COLUMN unknowable. Now `_row_unsafe()` (cursor-moving/clear
  CSIs) breaks the chain; `_col_unsafe()` (bare `\r`) only disqualifies
  that line's own gloss. Chain survives progress bars and prompt/echo
  redraws, so glosses finishing after a command ends (the common slow-LLM
  case) finally reach the screen.
- Smoke test upgraded to real dual-PTY semantics: cursor-up must be
  DECTCEM-gated (v2.5.6 contract); readline-native redraws exempt.

### Tests
- 112 unit tests + 8/8 regression + smoke (real dual-PTY) green;
  new tests red-first: HintTests, KnowledgeInstantTests,
  SelfEvolutionWiringTests, BracketedPastePrefixTests, test_knowledge.py.

## [2.6.0] - 2026-12-12

### Added
- **Classic fixed-log corpus** (`corpus.py`): exact full-line translations for
  invariant kernel log lines (fbcon/rfkill/random/Bluetooth stack/NET
  protocol families/BIOS RAM map/usbcore/Python Traceback...), matched
  before regex rules and LLM — zero latency, zero ambiguity, zero GPU cost.
  Focus domains per user: Linux kernel logs > AMD ROCm/GPU logs >
  inference-framework logs. User-extensible via `~/.termlogcn_corpus.json`
  (user entries override builtins; broken files are ignored safely).
- **LangGraph-style model factory** (`factory.py`):
  `init_translator("provider:model")` with a provider registry (strata/gufo/
  ark/openai presets) and clear precedence — explicit kwargs > spec model >
  env > provider preset > `~/.termlogcn.json` > defaults. One entry point for
  local (Gufo/Strata) and cloud (Ark/OpenAI-compatible) models. No provider
  given → legacy env/file behavior preserved.
- **Corpus mining tool** (`tools/corpus_mine.py`): extracts verbatim-repeated
  lines from capture files as classic-line candidates; outputs an editable
  JSON skeleton for `~/.termlogcn_corpus.json`.

### Changed
- `LogTranslator` consults the corpus first (`instant_gloss`/`blocking_translate`).
- `cli.build_translator` routes through `init_translator` (mock still wins).

## [2.5.6] - 2026-12-12

### Fixed
- **Cursor flicker during gloss write-back.** Gloss flush moves the real
  cursor up/down; the visible terminal cursor visibly jumped on every
  write-back. Flush output is now wrapped atomically with DECTCEM
  (`\x1b[?25l` ... `\x1b[?25h`): hide cursor, move/write, restore — all in
  a single `write()`. No-target flushes emit no cursor sequences at all.

### Changed
- Offscreen pending glosses are abandoned once (`_Record.abandoned`) so
  they stop being retried (and stop spamming `GLOSS_FLUSH_SKIP` every 2s
  forever with a stuck `pending=23`).

### Note
- Terminal scrollback above the visible screen cannot be annotated — that
  is a terminal limitation, not a tool bug. The translate-newest-first
  queue already maximizes coverage of what is on screen.

## [2.5.5] - 2026-12-12

### Fixed
- **Large dumps showed zero glosses for tens of minutes (critical).**
  User ran `sudo dmesg` (~655 lines): translations completed in FIFO order,
  so only lines that had already scrolled offscreen became ready, while the
  lines still visible at the bottom were queued last (~9s/line × 4 workers →
  30+ minutes of nothing on screen). The translator now uses a bounded
  **newest-first** work queue: the bottom (visible) lines are translated
  first.
- **Useless backlog wasted local GPU.** With >128-record dumps the record
  chain (maxlen=128) evicts old records, yet the old pool kept translating
  those lines forever; their glosses could never be written. The queue now
  caps at 64 pending lines and drops the OLDEST (already offscreen), and
  `queue_gloss()` cleanly refuses orphaned (evicted) records
  (`GLOSS_ORPHAN_SKIP`, `gloss_dropped` stat).
- **Model junk leaked into glosses.** Reasoning/analysis text
  (`思考过程：…`, `The user wants…`), `翻译：/翻译结果：` prefixes and
  multi-line bodies were written verbatim to the terminal. `sanitize_gloss()`
  now strips prefixes, rejects analysis lines, and collapses the gloss to a
  single line.

### Changed
- Parser uses 4 persistent worker threads over a bounded LIFO queue
  (replaces unbounded `ThreadPoolExecutor` FIFO submission).

## [2.5.2] - 2026-12-12

### Fixed
- **Async gloss never arrived on real terminals (critical).** PTY output ends
  lines with `\r\n` (ONLCR); the record marked any line containing `\r` as
  layout-unpredictable, so the gated backfill refused **every** real-terminal
  line and LLM glosses never appeared. `breaks_chain` now only inspects the
  line body (a bare `\r` inside/ending the body still breaks the chain).
- **Color loss protection.** If a line's SGR state is not self-closed (color
  spans multiple lines), the gloss is skipped entirely: appending a gloss with
  a trailing `\x1b[0m` would truncate the carried-over color and all
  following lines would lose it (user-observed blue dmesg lines turning
  plain). Self-closed lines (e.g. `dmesg --color=always` per-line color) keep
  their glosses.
- **Startup banner off by default** (user request: no extra output at all).
  Set `TERMLOGCN_BANNER=1` explicitly to show it.

### Added
- **Byte capture for diagnosis**: `touch ~/.termlogcn_capture` while the
  wrapped shell is running records raw inner-PTY bytes to
  `~/termlogcn_capture.in` and bytes written to the real terminal to
  `~/termlogcn_capture.out`, for exact diffing when something looks off.

## [2.5.1] - 2026-12-12

### Added
- **`logcn off` / `logcn on` / `logcn status`** — terminal commands to disable /
  re-enable / check the feature. Implemented as flag-file management of
  `~/.term_log_cn_off` and only affects terminals opened afterwards.
  `install.sh` now generates a `~/.local/bin/logcn` launcher pointing at the
  project; `--uninstall` removes it.

### Changed
- **Wi-Fi / cfg80211 lines are NOT covered by local rules** (user decision):
  lines like `wlp19s0: Connection to AP ... lost` / `authenticate with` /
  `RX AssocResp` deliberately fall through to the LLM fallback, which
  produces a full-line Chinese gloss asynchronously.

## [2.5.0] - 2026-12-12

### Fixed
- **sudo password prompt delayed / invisible (critical).** `sudo` writes its
  `Password:` prompt without a trailing newline; the line buffer used to hold
  it until a newline arrived, so the prompt appeared late or never and users
  typed their password blind (3 failed authentications in the field). Partial
  lines are now flushed as-is after 120 ms of idleness. Prompt-region bytes
  are never translated or glossed.
- **Raw output no longer blocked by translation (iron rule #1).** In 2.4.0 the
  LLM fallback was synchronous: every untranslated line waited 1–2 s for the
  local model before the raw bytes were shown. `sudo dmesg` felt frozen.

### Changed
- **Async gloss architecture (iron rule #2).** Raw lines are emitted the
  instant they arrive — the speed and form of original output are identical
  to a plain terminal. Local-rule glosses stay inline (zero delay). LLM
  fallback glosses are translated in a background worker and appended to the
  same line afterwards via a **gated cursor move**: the move only happens when
  a deterministic record chain proves the exact layout (contiguous records,
  all newline-terminated, no carriage-return/unknown CSI, terminal width
  unchanged, target rows visible on screen, gloss fits in the trailing
  whitespace). If any gate fails, the gloss is dropped — the original output
  is never touched. The cursor is always restored to its exact origin under
  the output lock.
- The old "no cursor movement ever" rule is superseded by the gated-append
  design; blind DECSC/DECRC overlays remain removed forever. See
  `target.md` for the full iron rules.

## [2.4.0] - 2026-12-12

### Added
- **Local LLM fallback support.** The wire protocol is OpenAI Chat Completions
  compatible; for this project the supported local engines are **Gufo** and
  **Strata** (both serve Qwen4-35B-A3B on `127.0.0.1:8080/v1`). Local URLs
  (`localhost` / `127.0.0.1` / `::1`) are enabled without an API key.
- **Persistent config file `~/.termlogcn.json`.** Environment variables still
  take precedence; supported keys: `base_url`, `model`, `api_key`, `local`,
  `timeout`, `max_tokens`. This makes the auto-injected shell work with a local
  model without editing `.bashrc` again.
- Added `tools/check_local_llm.py` to probe the configured endpoint before
  opening a real terminal.

### Changed
- Renamed the generic client to `ChatCompletionsTranslator`; `ArkTranslator`
  remains as a compatibility alias. Startup banner now shows the real backend
  name, e.g. `fallback=ChatCompletionsTranslator`.
- Default timeout is 30s for local endpoints (8s for remote) and `max_tokens`
  is configurable, because local MoE models can be slow on the first request.

### Note
- The fallback call is still **synchronous**: the gloss must be ready before
  `write_line()` emits the raw line, otherwise we would need cursor jumps,
  which are strictly forbidden. A slow local model will delay output lines;
  keep `TERMLOGCN_TIMEOUT` bounded and prefer local rules for hot paths.

## [2.3.2] - 2026-12-12

### Fixed
- **Command echo can no longer be translated when the OSC prompt marker is
  missing.** Real terminals showed a pasted command line receiving the USB
  translation suffix because readline/bracketed-paste redraw dropped the
  marker, leaving the parser in output mode. The parser now also recognizes a
  bare `user@host:~$` / `> ` prompt line, emits it verbatim, and treats the
  following line as command echo (never translated).
- **Re-assert the marked prompt before every prompt.** The generated rcfile
  now appends a `PROMPT_COMMAND` hook that resets `PS1/PS2`, so a user
  `.bashrc` that rewrites `PS1` dynamically cannot silently disable marker
  detection.

## [2.3.1] - 2026-12-12

### Fixed
- **Prompt marker matched in both forms.** Real bash/readline strips the
  `\\x01`/`\\x02` wrappers from PS1 before writing to the PTY, so the parser
  now accepts both the wrapped and bare OSC marker. Previously command echoes
  could be treated as log lines.
- **Alt-screen state can no longer get stuck.** If a pager/editor emitted
  alt-screen-on but its off sequence was missed, every later line stayed in
  raw passthrough mode (zero translations). Seeing a new prompt now resets it.
- **Overlay enabled for interactive shells even if stdout TTY detection fails.**
  The injected block already guards with `[ -t 0 ]`, so a real TTY on stdin is
  enough; only `--stdin` pipe mode requires `isatty(stdout)`.
- Added a stderr startup banner (`[term-log-cn ...] active | overlay=on/off`)
  and an optional diagnostic log at `~/.termlogcn_debug.log` to pinpoint where
  output is dropped on real terminals.

## [2.3.0] - 2026-12-12

### Fixed (critical)
- **Cursor-jump overlay removed.** The old renderer wrote the raw line first,
  then used `DECSC/DECRC` (`ESC 7`/`ESC 8`) plus a large cursor-up jump to paint
  the translation back onto the line. In a real interactive shell this corrupts
  the cursor: asynchronous translations landed on the input line and were
  executed as commands (user reproduced `"份额为: command not found"`). The
  renderer is now `OutputManager.write_line()`: raw text and its translation are
  written in a **single write**, the cursor only moves forward. No save/restore,
  no cursor-up — it is now physically impossible to contaminate the command line
  or alter the original log.
- **PS1 prompt marker was being overwritten.** Debian's default `~/.bashrc`
  unconditionally reassigns `PS1`, wiping the injected OSC marker, so command
  echoes were treated as log lines and translated. The wrapper now launches bash
  with a generated `--rcfile` that sources the user's `.bashrc` first and then
  re-asserts the marked `PS1/PS2` last.

### Changed
- Fallback translation (`--mock-llm` / cloud) is now synchronous and returns a
  string that is spliced into `write_line()`. With no API key the translator is
  `None`, so there is zero blocking. Removed the background overlay callback that
  caused the corruption. `draw_overlay()` is retained as a no-op for compatibility.
- `OutputParser` now passes prompt/command-echo bytes through verbatim (visible to
  the user) but never translates them.
- `tools/reproduce_bugs.py` verifies both fixes deterministically.

## [2.2.0] - 2026-12-12

### Added
- Offline `MockTranslator` (`mock.py`) implementing the same `Translator`
  protocol as the cloud client, so the full async fallback pipeline can be
  tested locally with no API key or network. Enable with `--mock-llm` or
  `TERMLOGCN_MOCK_LLM=1`; optional `TERMLOGCN_MOCK_DELAY` simulates latency.
- `tools/local_smoke_test.py`: end-to-end test that runs a real double-PTY
  session when `/dev/ptmx` is available, otherwise feeds a simulated bash
  stream through the real parser/renderer/fallback pipeline.
- 6 new unit tests for the mock translator and its async cache/overlay path
  (total 32).

## [2.1.0] - 2026-12-12

### Changed
- Refactored the single 866-line script into a standard `src/term_log_cn/` package:
  `width`, `rules`, `output`, `cloud`, `parser`, `shell`, `cli`, `translator`.
- Added a pluggable `Translator` protocol; the Ark/OpenAI-compatible client is now
  one implementation behind `AsyncTranslator`.
- Root `term_log_cn.py` kept as a compatibility shim so existing commands still work.

### Fixed
- Overlay positioning no longer uses DOM/Range-style measurements. A deterministic
  column grid is the single source of truth: translation starts strictly after the
  last used column of the final physical line and is truncated to fit.
- Cursor return after a wrapped line is now exactly one row up (previously it moved
  up by the full row count, landing on the first line and overlapping the original).

### Added
- `install.sh` for one-command auto-injection into `~/.bashrc`, with `--uninstall`
  and `--dry-run`, disabled via `~/.term_log_cn_off`.
- Unit test suite (26 tests) covering column math, non-overlap, raw-byte fidelity,
  prompt/alt-screen parsing, and local rules.

## [2.0.0] - 2026-12-11

- Initial working PTY wrapper with line-by-line translation and right-side overlay.
