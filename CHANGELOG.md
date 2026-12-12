# Changelog

All notable changes to this project are documented here.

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
