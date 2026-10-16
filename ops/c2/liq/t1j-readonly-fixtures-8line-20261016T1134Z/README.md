# T1J 只读拷贝：生产账本 8 行 + not_submitted 永久证据（2026-10-16T11:34Z）

- 来源：实盘机 18.188.1.151，scp 只读拷贝，未改生产任何文件。
- `production-ledger-8line-readonly-copy.jsonl` = 生产 `rh-native-wei-ledger.jsonl`，SHA a479103b…（8 行：seq5 not_submitted 3e5ddb06；seq6 reserve 26553611；seq7 unknown）。
- `not-submitted-evidence/` = 生产 `rh-native-wei-ledger.not-submitted-evidence/` 12 个文件。REMOTE-SHA256 与 LOCAL-SHA256 逐项一致（13/13）。
- 注意：seq5 的 artifacts 记录的是实盘机绝对路径 `/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence/...`，`_load()` 会按该路径重读。Mac 上测试须用测试内的路径重映射（monkeypatch 只限测试代码），不得改生产代码的路径校验；或在 AMD/实盘机副本目录内按相同绝对路径跑。
