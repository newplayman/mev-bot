[DONE] T682 COMPONENT_PENDING_ROOT_REVIEW

# T682 T681 required runtime closure and real T677 import regression

Scope was limited to local preparation and the two authorized source files. `receive_perf_package.py` was copied from T681 unchanged. No T672/T677 source, harness, config, policy, or tar bytes were changed. No SSH, remote execution, RPC, key/wallet access, production lock/ledger access, initialization, transport, or performance scan occurred.

## Runtime import rule

`import_perf_only.py` now requires only `eth_utils` and `Crypto`, the third-party roots on the frozen `perf_cursor.py` → `r7_batch.py` actual import path. `eth_account` remains recorded among the 15 metadata-present distributions but is classified as lazy signer-only and is not loaded to make perf-only import pass. The helper still validates actual module paths/file SHA, frozen harness path/SHA, ABI, and missing/invalid module refusal. There is no CLI module/path override.

## Real T677 regression and tests

A fresh local CPython 3.13.2 arm64 `python -B -c` child imported the original T677 `bundle/perf_cursor.py` under module name `t677_real_import_regression`, then passed that real module and `sys.modules` to the fixed helper validator. It did not preload fake third-party modules. Observed: `eth_utils` and `Crypto` loaded with actual module paths and SHA; `eth_account` absent; `main_called=false`; `run_called=false`; T677 `NETWORK_ATTEMPTS=0`; rc 0; stderr empty. Exact argv, cwd, sanitized environment, stdout/stderr/rc and hashes are in `T677-REAL-IMPORT-COMMAND.json` and `T677-REAL-IMPORT.*`. This is a Mac-only regression, not an Ohio/Linux import or run result.

Specialized offline suite: `TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t682-t681-import-runtime-closure-same-luna-high-20261017T005734Z/tmp python3 -B /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t682-t681-import-runtime-closure-same-luna-high-20261017T005734Z/evidence/test_perf_execution_materials.py`; 10 tests passed, rc 0. Captured original streams and rc are `test_perf_execution_materials.stdout`, `.stderr`, `.rc`. The suite covers the byte-identical 46-member receiver fixture, fail-closed existing paths/symlinks/traversal/hash errors, metadata not implying Ohio readiness, sensitive-I/O/network guards, required module refusal, and the real T677 import regression. Synthetic modules occur only in the explicit offline helper seam test; the real regression uses the original bundle and actual installed modules.

An earlier fixture attempt failed because a fixture reused an existing temporary `bundle` directory; it is preserved as `test-attempt1.*`. The corrected fixture and final 10-test run passed. T681 original files and run evidence remain read-only at their original OUT.

## Frozen references and pending gates

Original T677 tar: 280515 bytes, SHA-256 `5df70b637fc3e6fe83dd87af6dcb1a6579fb084ae18fcae027013ebf6bff2dbf`; 46 unique regular members. Frozen harness SHA-256 `c38762bd78cc55b0f8e3f045e28fa6ab8d7507c62842548e6f52a060691b8a78`. Receiver SHA-256 `0f5cc64d00ecd4f4eb25a9369a6b7410290872500805178c963c2e9d919f9d13`, byte-identical to T681. Importer SHA-256 `c1b542dce97ed9ed42a4436e8a4f39c0f9ccd6b132e8d866cc1b028964dc0c50`; test SHA-256 `a63bb48a081b61aa13b161642ddedc0f7342752a2cc7ce6fe174b8890d677836`.

The preserved T680 Linux metadata source remains metadata/filehash evidence only: original stdout SHA-256 `9db3422aa1ebf0719f6f612b74a747801128f894eeddf04242028cc8df2393ad`, source JSONL row SHA-256 `20c21b85f0b5a39a9747c65748a4b11a8b48d3127c7a4d59e924f07ad5c67d1f`, 15 metadata records. Ohio interpreter is fixed at `/home/ubuntu/probe_venv/bin/python3` (CPython 3.14.4 Linux aarch64), but Linux actual import remains unexecuted. Linux import, transport, and perf argv remain DRAFT; `ohio_runnable=false`, funds/C4/performance are not passed. Component status is `COMPONENT_PENDING_ROOT_REVIEW`.

The precise changes to the dependency and execution bindings are enumerated in `BINDING-CHANGES.md`; source diff is `T681-T682-minimal.diff`. `TOTAL-MANIFEST.json` inventories the delivered files and hashes. No repository/TASKS/old OUT write was made.
