[DONE] T500 native62241 同作者窄重基与离线回归完成；当日 proof / A 审未齐，生产 NOT_READY

## 候选

新候选：[candidate-r3-native62241-20261016T145619Z](candidate-r3-native62241-20261016T145619Z/)。基于已验收 T471 bridge 候选，未重开 R8 分叉。T473 `native_wei.py` SHA `62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59` 和 `early_smoke.py` SHA `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd` 按原字节复制；仅更新 baseline pins、协调器接缝和测试/合成夹具。T449 bridge SHA `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`、R2 sender `98ab1262…dc2262`、create entrypoint `ca5f26c7…a167a4b`、ledger rebuilder `8a1a4523…6c20d8`、runtime `adc63869…96e8d4` 均已按 SHA 核对。

相对 T471：17 个原文件字节不变，5 个文件变更（两处 pin、adapter proof gate、native 两份 pin 副本、early_smoke 副本），13 个文件新增（审计引用副本、synthetic fixture/test/build script）。清单与逐文件差异见 [SOURCE-MANIFEST.json](candidate-r3-native62241-20261016T145619Z/SOURCE-MANIFEST.json)、[FILE-DIFF-T500.json](FILE-DIFF-T500.json)、[T500-T471-NARROW.patch](T500-T471-NARROW.patch)。候选 manifest 覆盖 35 个候选文件。

## 检查结果

- 合成 11 行 native ledger（9 行前缀加 terminal reserve/settle）通过 frozen native 与 R3 verifier：nonce 320、累计 `70810646466000 wei`、新 fee `665544816000 wei`。没有把它称为 T497 生产 ledger，未编造生产 SHA。
- 当日 proof 缺失拒绝；当日 proof 仅覆盖 nonce 319 而 ledger next nonce 已为 320 时拒绝。proof gate 在 readonly RPC 前、send 的生产 lock 外先检一次，进锁后复核。
- cross-sender `source_files` 对有效文件逐项核路径与 SHA；缺 archive、错 SHA、未知 hook/source class 均拒。T471 桥、过期/maxBlock、protected minProfit、两 submit 分支等旧回归保留。
- 最终整合回归 **32/32 通过，exit 0**；原始结果在 [native-rebase-integrated-002](test-runs/native-rebase-integrated-002/)。T471 已接受的 12 个 R2/R3 历史输出和 4 个 bridge-suite 输出已字节级复制，位置为 `regression-original/` 与 `test-runs/final-integrated-001/`；原套件本轮未重跑。
- `send_once` 默认 `submit_post=None` 会选择 `official_submit_post`，不是死码；它固定官方 URL/UA/8s、单请求。冻结 direct `R2Submitter(post=None)` 不由 coordinator 默认分支触发，但另有 127 假服务回归。T500 故障 mock 只调用一次，无 auth header、无重试。

## 生产状态

**NOT_READY。** 没有读取/核对 T497 原始 11 行生产 ledger、当日 proof 的原件和 source SHA，也没有做完整 A 类独审或最终实盘只读 gate。6h、POSTHOC-lite 与新的有效用户批次授权不在此候选的测试里；生产默认 readonly/live disabled。未调用真实 key、签名、发送、官方 RPC/feed、SSH、生产锁或账本写入；未改节点、SMOKE/native 原语、bridge、route、money caps 或 LIVE_STOP/ARMED。

数量口径：17/5/13 统计的是 SOURCE-MANIFEST 覆盖的源码/夹具文件；SOURCE-MANIFEST.json 本身重生成并在 FILE-DIFF-T500.json 单独列示。
