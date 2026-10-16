[DONE] T-626 component candidate ready for T1K review

## Scope and state

- Candidate and all new evidence are under this OUT only. The main repo and T595 originals were not modified. `T2_NAME=cliq` has no matching central `ROLE_CN.md`; work followed the task’s explicit scope and the loaded protocol.
- Baseline T595 manifest SHA-256: `c7f2056751d75aa8f0e10d095217b25d0849da9c4af50f3795491992a9951766`; verified manifest record says 5,947 candidate files, 989 dependencies, 9 pins, `MATCH`, source state `NOT_READY`. R7 user-auth SHA-256: `7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e`. The preserved constants remain probe 0, per-arb `1e14`, daily `5e14`, cumulative `2e15`, floor `4e14`, rollback `3.9e14`, and freshness `300 ms`.
- 62 files copied from the curated T599 `source/` closure with per-file source/output SHA mapping. Only `src/r7_batch.py`, `src/arb_candidate.py`, and new `src/test_t626_component.py` differ; exact diff is `DIFF-T626.patch`.
- All 9 AUTHORITATIVE-FREEZE pins match byte-for-byte. The pre-change decoder is preserved at `references/arb_candidate-T595-original.py` and is reference-only.

## Changes and tests

- `r7_batch.main` preserves sender `status` from `send_once`; source record hash and offset are still attached. Nested receipt/runtime ledger behavior and fuse rules are untouched.
- Decoder now accepts only `venue == 3`; venue 2 fails `VENUE_V3_ONLY`, including empty poolKey. Positive V3 input is the 4-leg public unsigned calldata from T615 event 3032 (SHA-256 `749f755ad4969860df6b57e6d8aad7fc43a7bf9e4e270aadac9376fab5469d12`).
- Command: `TMPDIR="$OUT/test-tmp" PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -s test_t626_component.py` from `candidate/src`. Exit 0; stdout is `...` / `3 passed in 0.15s`; stderr empty. Full stdout, stderr, exit code and command record are in `evidence/`.
- The tests exercise actual `r7_batch.main` assembly with process-local collaborators and `ArbCoordinator.send_once → validate_intent → decode_arb_calldata`; V2 fails with exact venue reason before lock/key/reserve/submit (all counters 0). Rollback, settled success, and UNKNOWN remain distinct. No real RPC/socket/client, signing key, raw signed transaction, wallet lock, or ledger was used. The V2 test asserts key/reserve/submit/lock counters all equal 0; the main-path test replaces the RPC adapter with an empty process-local stub. No C3 or chain simulation was run.

## Cursor/bootstrap and remaining boundaries

- `CURSOR-BOOTSTRAP-PLAN-T626.json` binds the producer path from T615 metadata to `run20261016T210926Z`. The archive is only a snapshot (10,972,066 bytes / 6,671 lines / SHA above); live inode, current line boundary, current prefix SHA, current boot/mono, and start offset are all `NOT_READ`, therefore `NOT_READY`. No zero/latest values were fabricated.
- Cursor and one-time held-lock genesis are plan-only. Current CLI has no cursor argument; draft is explicitly not runnable. The stale-prefix rule requires exact pre-reviewed byte prefix/hash/line boundary and proof all eligible rows are already terminal; malformed/torn rows fail closed. Age stays tied to same-boot original mono, including lock wait through 300 ms.
- No source changes to tax scope, RPC interface, runtime/native pinned files, nonce, cap, rollback, fuse, or sender. Existing test search found no prior positive V2 expectation at `decode_arb_calldata`; V2 candidate preflight tests already reject V2 before calldata access. The T551 sample dependency needed to execute that older suite is absent from the curated closure, so it was not run. Four REJECTs remain pending real trace and separate review. No FINAL-BINDINGS or user paste text is produced.

## Review artifacts

- `SOURCE-MANIFEST-T626.json`, `evidence/source-integrity.stdout`, and `evidence/9pin-check.json`: source mapping/SHA and all 9 pin comparisons; integrity exit 0, unauthorized differences 0.
- `DIFF-T626.patch`: complete three-file delta.
- `evidence/focused.stdout`, `evidence/focused.stderr`, `evidence/focused.exit`, `evidence/TEST-COMMAND.json`: actual run record.
- No RPC/SSH/network request was issued; test collaborators are process-local stubs.
