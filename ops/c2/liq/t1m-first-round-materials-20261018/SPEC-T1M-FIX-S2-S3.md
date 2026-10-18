# 执行方式（最重要，先读）

**不要写方案、不要问、不要等批准——没有人会回复你。** 直接改、输出、结束。**你只有 Read / Edit / Write 可用，Bash 基本全被拦——这是预期的，不要试图绕，不要因为跑不了命令而停手。本轮不需要你跑任何命令、不需要你算任何哈希、不需要你跑测试。全部验证由一级在你退出后实跑。**

**不得新建或修改 `conftest.py`、`pytest.ini`、`sitecustomize.py`；不得替换 `time.time`、`datetime.now` 或任何时间来源；不得改任何资金帽、次数帽、余额底线、熔断阈值、nonce 逻辑、签名顺序、提交路径；不得动 9 个冻结 pin；不得触碰 `candidate-final-r3`（冻结原件）。**

# 背景

非作者独立评审（2026-10-18T08:55Z）在已 ACCEPT 的 (b) 改动上提出两条 SHOULD-FIX，一级复核后**均确认成立**，本轮只修这两条。两处都是**收紧或删减**，不放宽任何闸。

# 改动 F1（关键）：把新鲜度闸前移到写入预留之前

文件 `candidate-b1/src/arb_runtime_adapter.py`，函数 `send_once`。

现状顺序（行号约 2065–2077）：
```
            # Last eth_simulateV1 before signing; kept before reservation so a stale
            # candidate fails without an aborted (ledger-stopping) event.
            import sim_assert
            sim_assert.refresh_and_simulate(self.rpc, self.config, intent)
            attempt_id = f"t434-{intent.kind}-{time.time_ns()}-{len(state['events'])}"
            reservation = {...}
            self.ledger.append(reservation, lock=lock)
            try:
                check_stop_sentinels(self.config.stop_sentinels)
                validate_producer_freshness(intent, test_fixture=allow_fixture)
```

问题：`refresh_and_simulate` 要做多次 RPC（`eth_getCode` × N、`eth_getStorageAt`、`eth_simulateV1`）。若这些往返把"候选构造 → 签前"的耗时推过 300 ms 的新鲜度窗口，失败点落在**预留已写入之后**（`try` 内第 2 行），异常走到 `except` 分支写入 `aborted` 事件，而扩展账本状态机对 `aborted` 直接 `state["stopped"] = True`（本文件约 971 行）——**整批永久停轮**，按授权原文停轮不自动复位。作者注释已意识到该危险并把模拟放在预留前，但没有把新鲜度闸一起前移。

**改法**：在 `sim_assert.refresh_and_simulate(self.rpc, self.config, intent)` 这一行**之后**、`attempt_id = ...` 这一行**之前**，插入两行（缩进与相邻行完全一致）：

```python
            # S2: a candidate that went stale during the simulation must fail here,
            # before the reservation, so it never writes a ledger-stopping aborted event.
            validate_producer_freshness(intent, test_fixture=allow_fixture)
```

**`try` 块内原有的那次 `validate_producer_freshness` 必须原样保留**（它守的是签名前的最后一刻），不许删、不许挪。本次是**新增一次更早的检查**，不是移动。

# 改动 F2：删掉派生期那次重复模拟

文件 `candidate-b1/src/record_inputs.py`，函数 `derive_intent`。

删除这一整行（约第 184 行）：
```python
    scope_context["simulation"] = sim_assert.simulate(rpc, config, expected_context)
```

**只删这一行**，上一行的 `scope_context = sim_assert.prepare(inputs, expected_context, config, rpc)` 必须保留。

理由（一级裁决）：CHANGE-SPEC-B §8.3 明确把"三处重复模拟合并为签前最后一次"，且 §8 开头写明"与上文冲突处以本节为准"，故 §4#2 要求的派生期模拟已被 §8.3 取代；用户 07:21Z 贴出的授权原文写的是"签前只模拟一次（最终交易形状确定之后、签名之前）"，保留两次与原文不符；两次模拟还会把 F1 所说的耗时风险翻倍。
一级已核实删除安全：`sim_assert._current()` 比对 `sim_context` 时显式剔除 `'simulation'` 键（`{k:v for k,v in recorded.items() if k!='simulation'}`），`verify_simulation()` 只读 `recorded.get('context')`，`readonly_preflight` 返回的 `sim_context_sha256` 只是对现有内容取哈希、未被任何上游钉死。**没有任何消费点要求该键存在。**

# 输出（stdout 末尾原样给出，不要跑命令）

1. 用 Read 工具读回 `candidate-b1/src/arb_runtime_adapter.py` 中 `send_once` 里从 `# Last eth_simulateV1` 到 `validate_producer_freshness` 第二次出现为止的那一段，原样贴出。
2. 用 Read 工具读回 `candidate-b1/src/record_inputs.py` 第 176–190 行，原样贴出。
3. 一句话说明：除上述两处外没有改动任何文件。
4. 写 `DELIVERY/MANIFEST-FIX-S2-S3.md`：两处的改动前后各一行、你没做哪些事、以及任何不确定的地方。
