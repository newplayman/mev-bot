[BLOCKED] T1K shadow cutover stopped before staging: approved relay PID 89640 is absent

## Decision

The ART approval `ops/c2/liq/reviews/T1K-SHADOW-CUTOVER-20261016T210351Z.json` matched SHA256 `34182429a6935018b3b6e308f929dbdc0cfe6376d837d277512a952f0e941d5e`. The approved monitor source and manifest also matched `01ff3d12…23d018f` and `f46caf31…076b282e`.

Immediate target read-only baseline check returned exit 21 / `STOP_BASELINE_MISMATCH`: approved relay PID 89640 was absent. Per the approval mismatch rule, execution stopped before staging the monitor or changing any process.

## Read-only evidence

- Target `ip-172-31-17-139`, capture `2026-10-16T21:05:57Z`.
- Old PID 2463797 matched exe `/home/ubuntu/ohio_research/g31d-20261016T095343Z/bin/g2-live-shadow` and start_ticks `40567736`; the approved read-only identity script independently returned `EXPECTED_OLD_PID_IDENTITY_PASS` (exit 0).
- Base PID 3696337 matched `/usr/bin/python3.14`, start_ticks `20533147`; the required relay PID 89640 did not exist.
- Native ledger: 11 rows, SHA256 `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`.
- Shared connection ledgers remained regular 0600 files with no permanent-stop entries: 9 rows, SHA256 `671619117f9d585838c59e72246926703dfb99b9f08270e929af9eebb1956eca`; 6 rows, SHA256 `e4bca4c24d1117bf012ef99c2da67f3916c3a41a97594d6fd5e145b248ed9015`.
- Read-only node checks: latest=pending=320; balance `1797424455911195` wei; head age 1.947 s.
- Both established connections (9642, 8548) were still owned by old PID 2463797. Base was alive. Old/new STOP and PERMANENT_STOP paths were absent. New run, monitor file, and monitor tmux session were absent.
- Full structured check output was returned directly by the command; this report records its decision fields and values. No output containing credentials was requested or emitted.

## Actions not taken

No monitor staging, TERM, post-stop-zero check, new tmux start, watcher start, rollback, or service/feed change. The old shadow and both connections remain untouched. No wallet, key, ledger, or STOP mutation occurred. Await a new T1K decision addressing the absent relay PID before any cutover attempt.
