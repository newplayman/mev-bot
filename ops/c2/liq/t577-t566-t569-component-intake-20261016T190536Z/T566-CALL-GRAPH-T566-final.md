# T566 调用图与审计点

## 入口和journal

- 实际 CLI 入口是 `src/arb_candidate.py:1088-1090`，已改为直接调用 `r7_batch.main()`；不再把默认入口交给单条 `arb_runtime_adapter.main()`。
- `src/r7_batch.py:367-400` 解析只读/实时共有参数：`--config`、`--evidence-manifest`、`--journal`、`--output`、`--extension-ledger`、`--wallet-lock`、`--final-level1-record`。模式/输出/ledger/lock 四项随运行方式或批次路径改变；其余参数同形。输出用 `O_EXCL` 新建。
- `iter_complete_jsonl()` 位于 `src/r7_batch.py:300-349`。只读模式读完当前完整journal后退出；实时模式跟随追加到固定批次截止。输入用 `O_NOFOLLOW`、固定inode核验、拒绝截断/替换和撕裂末行；不写collector游标。

## 每条记录的前置绑定

- `bind_t551_record()` 在 `src/r7_batch.py:120-264`。先以 `_source_route()` 检查2–4条V3、WETH闭环、批准池、空key及token连续性，再校验原始小写calldata的SHA/长度、用冻结decoder核每个字段，并调用同一冻结 `bridge.build()` 与 `bind_posthoc_record()`。不会自行实现ABI编码。
- `validate_t551_freshness()` 在 `src/r7_batch.py:266-297`。只接受同机boot、`linux:CLOCK_MONOTONIC`、构造点时间差不超过300ms；LAB样本无sender资格。
- 未建模/V2/hook在取intent、进入协调器、reserve、签名之前拒绝。T551历史source_line 130样本可证明原始BOUND重建（900 bytes，SHA `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b`）；它明确是LAB回放，只用于历史绑定测试。

## 共享协调器与资金路径

- `r7_batch.main()` 先加载运行配置和完整evidence bundle；`load_evidence_bundle()` 对每个cross-sender `source_files`逐项读取并重核SHA（`src/arb_runtime_adapter.py:159-179,413-440`）。实时启动另在首次读取journal前校验同一路径的一级最终绑定（`r7_batch.py:381-395`）。
- 当前T551 writer没有写入批量协调器需要的intent/gas/tax文件引用。此时 `r7_batch.py:412-424` 将缺项写入只追加结果文件并停止实时路径，不进入协调器。
- 若存在完整、SHA绑定的intent证据，批量入口调用既有 `ArbCoordinator.readonly_preflight()` 或 `send_once()`；只读路径在 `arb_runtime_adapter.py:1705-1751`，共享发送路径在 `:1753-1874`。
- 两条路径复用 `validate_intent()`（`:1266-1383`）、same-boot freshness（`:1520-1547`）和 `read_snapshot()`（`:1385-1432`）。发送路径持同一共享 `WalletLock` 后刷新evidence/native/extension；锁内做latest/pending、余额、canonical head、runtime/owner、费用/预算检查，才进入 `R2FileSigner`，提交后用原15确认与回执/余额/nonce收尾。
- `src/arb_runtime_adapter.py:1853-1854` 默认提供官方post callback给 `R2Submitter`；`src/sender_primitive.py:48-71` 固定HTTPS host、UA、8秒、单POST且不重试。另一条 `R2Submitter(post=None)` 在 `sender_primitive.py:74-95` 直接委托冻结 `r2_sender.SubmitTransport`。两分支均以127假服务回归：`test_bridge_integration.py:213,240`。

## 本轮验证边界

- `99 passed` 的全套回归包含预算/stop/fuse、原native读入、两笔320→321串行共享协调器、bridge历史字节和两种submit分支；它在socket拦截器下只访问127.0.0.1。
- 本轮没有完整跑 `r7_batch` 只读CLI到RPC签前边界：T551提供的两行是LAB回放，且正式writer不产生其必需的外部source-bound gas/tax/intent references。详见 `LIMITATIONS-T566.md`。
