# Changelog

All notable changes to this project are documented here.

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
