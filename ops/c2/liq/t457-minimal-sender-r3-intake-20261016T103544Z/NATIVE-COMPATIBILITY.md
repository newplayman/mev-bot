# T273 native ledger 兼容核验

- 原始测试源：`src/tests/test_native_ledger_rebuild.py`，从 T273 候选逐字节复制；SHA-256 `a1cd62e3a9b84fe0ed3d22abe483cba6bcb42f08daf4e10b0e563610994bbb88`。
- 子集 runner：`src/run_native_compat_subset.py`，SHA-256 `8096a5f523b92f04768b1243ad3e3d7391e89e2f6a4afaddd7d2b8a65a094d5c`。选择运行原测试中的 9 项；另外 3 项会覆写/重建既有测试证据，按本任务不覆盖规则跳过。最终原始输出在 `candidate-r3-20261016T101500Z/src/test-artifacts/test-run-r3-fix-20261016T102700Z/`：exit 0，`Ran 9 tests ... OK`。原始 stdout/stderr/exit-code 文件均保留。
- R3 的 `test_r3_incremental_v3.py` 6 项全通过。其 native 项验证：五行 UNKNOWN 副本仍被原生 reader 拒绝且输入未改；独立 `mkdtemp` 副本调用 T273 `NativeWeiLedger.append_not_submitted` 后可读为六行，nonce 319 与 cumulative/envelope 70,145,101,650,000 wei 保持不变。临时目录均留在 `src/test-artifacts/`。
- 六行输出副本哈希（留存的各轮输出，内容长度均 5,110 bytes / 6 行）：
  - `src/test-artifacts/r3-native-terminal-531paw66/native-ledger-copy.jsonl` — `4c108d18a71323924919e6ed5223c639ba12e812b600a4cfdad8368568ea3539`
  - `src/test-artifacts/r3-native-terminal-dflho_xm/native-ledger-copy.jsonl` — `a4de7e5eb0b4b5a70be9c5ef5913c004616cc0ba9764ee925bac3b5bf4b3d898`
  - `src/test-artifacts/r3-native-terminal-j6t81fgy/native-ledger-copy.jsonl` — `26570d802dd00fb882ef8072dcf7ebd82b8015e806e849b39505b196e6a428ca`
- 原始五行只读副本：`fixtures/native/production-ledger-five-rows.jsonl`，SHA-256 `caece7c1b68b6c6aa73c36eb3b694822207d99c5154d7671960765a0b2fea234`。测试不在该源副本上追加。
- T273 `native_wei.py` SHA-256 `25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302`；`native_ledger_rebuild.py` 原字节 SHA-256 `8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8`。
