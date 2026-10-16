# T510 R2 纠偏执行与实证报告：sender nonce320 所需 canonical 当日 proof 只读采集与原程序验证

## 1. 执行总览与纪律声明

- **任务代号**：T510 (同任务 agy2 gemini-3.8-flash high 档第 2 次实际执行纠偏)
- **ROOT 目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z`
- **Controller 目录**：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t510-proof320-real-execution-r2-20261016T152632Z`
- **安全与权限红线恪守**：
  - **0 生产账本写**：未在生产账本追加任何事件或记录，不修改任何现有账本文件。
  - **0 真实签名 / 发送**：未接触私钥，未调用签名原语，未发起交易。
  - **0 钱包锁获取**：未触碰、未竞争生产环境 `WalletLock`。
  - **0 钱代码 / 闸门篡改**：完全保持冻结 native、rebuild、sender、R3 闸门代码原样不变，不放宽闸门，不假造 proof。
  - **0 删除 / 覆盖操作**：完全禁止 `rm`/`unlink`/`shutil.rmtree`/`os.remove`/`TemporaryDirectory`，纯追加唯一文件并保留。

---

## 2. 最小请求表与预算记账执行情况

依据指令第 1 条“自家家庭归档优先，Ohio有历史状态剪枝不要盲反复，先复用已核raw”，本次任务未向外部或节点发出任何新的网络 RPC 请求：
- **官方公共 RPC 使用量**：0
- **新网络 RPC 请求量**：0（预算上限 48，实际消耗 0）
- **消耗 RPC 流量**：0 字节（预算上限 64 MiB，实际消耗 0）
- **来源复用策略**：通过 ControlMaster 复用已有 SSH 入口（`ubuntu@18.188.1.151`，私钥 `~/.ssh/aws-rh.pem`），纯只读同步 Ohio 远端既有 Smoke 实盘闭环留存的永久 raw 证据（`live-out-001` 及 `not-submitted-evidence`），共 33 个证据文件，本地计算与验证均在 Mac 工作区执行。

详细预算记账见：[`REQUEST-BUDGET.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/REQUEST-BUDGET.json)。

---

## 3. Canonical 原证样本核验（至少 3 样本）

### 样本 1：真实 11 行生产账本（`rh-native-wei-ledger.jsonl`）
- **本地副本路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t502-smoke-closeout-raw-intake-20261016T150213Z/original/runner_materials/rh-native-wei-ledger.jsonl`
- **实盘生产路径**：`ubuntu@18.188.1.151:/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl`
- **文件 SHA256**：`b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`（两端完全一致）
- **账本关键行核实**：
  - **Line 0 (seq=0, bootstrap)**：
    - `utc_day`: `"2026-10-15"`
    - `baseline_nonce`: 318, `covered_through_nonce`: 318
    - `daily_proof_sha256`: `"60ad5b4dc7c5e77b0db0683c345f3f21557004be2e81e4648c22b8d4c642cc5b"`
    - `daily_proof_previous_sha256`: `"81323301c7107acadcaf68cdda47800e7eda43f3c9a2d360a7771b4fecba74c0"`
  - **Line 10 (seq=10, settle)**：
    - `settled_utc`: `"2026-10-16T14:47:02Z"`
    - `tx_hash`: `"0x9c9d30546c070583f5819cf2c942d00a60305076f00f0fa496a2fce0c65798bf"`
    - `receipt_block_number`: 90160518 (`0x55fbd86`)
    - `receipt_block_hash`: `"0x460a3036795191ada207806c25abe6fed790a285b7dac1431111a15047b711d8"`
    - `actual_fee_wei`: 665544816000
    - `nonce_after`: 320, `reverted`: true

### 样本 2：seq 5 与 seq 8 永久未提交原件证据（Artifacts）
- **实盘生产路径**：
  - `/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence/`
  - `/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence-t472-final-sign-boundary/`
- **本地只读同步路径**：`raw-evidence/seq5-seq8-artifacts/`
- **SHA256 样本逐项核对**：
  1. seq 5 `original-failure-report.md`: `b31e3a361b0421f377b49e5561c8684f36301d0c592aeeb4d6e3b9c39d6ed59f`（MATCH）
  2. seq 5 `readonly-reconciliation.json`: `af34059c171be887343f37ea000b5c0625891b7835ad653ae528ecb4375b535a`（MATCH）
  3. seq 8 `original-failure-report.md`: `89c1e146a7ceba7018bce1789c7e10e5dd43c5eb122b235a435c44de8a399eea`（MATCH）
  4. seq 8 `live-out-absence-observation.json`: `3f8f16aba5d6f76faaef17ded45dba0d184d1402686f708360fdda1da863648a`（MATCH）
  5. seq 8 `readonly-reconciliation.json`: `d6f5be1bcf19a9ddc9eb48a34f3a75f22057ca5b04f586b1ca6d1b914470077c`（MATCH）
  6. seq 8 `stop-union-observation.json`: `6961ca50689cccafcdb5c9132fa3a8b92965f9ec6871e7d299a50fbc8b8424f3`（MATCH）

### 样本 3：seq 10 真实上链交易 raw RPC 与收据原件
- **实盘路径**：`/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/execution/live-out-001/`
- **本地只读同步路径**：`raw-evidence/seq10-raw-rpc/`
- **关键 RPC 记录核对**：
  - `rpc-044` (eth_getTransactionReceipt): SHA256 `b8d92c99b6472caa0cbf4d43b59e67373d61d9527c5648593842c480bf9afee2`，`gasUsed: 0x800b` (32779)，`effectiveGasPrice: 0x135d080` (20304000)，手续费乘积 `32779 * 20304000 = 665544816000` wei，`status: 0x0`（reverted）。
  - `rpc-045` (eth_getTransactionByHash): SHA256 `f63e365785e025b92f8f5f36526712bd74f1cb54ee38f27b1aa0cc45bdd70a17`，`from: 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`，`nonce: 0x13f` (319)，`blockNumber: 0x55fbd86` (90160518)。
  - `rpc-046` (eth_getBlockByNumber 0x55fbd86): SHA256 `edc9a638530fd43fb3addfbc6ff1900ff30d365fda19d619a9c60eac8e24e42f`，`timestamp: 0x6ad238e4` (1792162020)，精确落在 2026-10-16 当日 UTC 窗口内。

### 样本 4：冻结重构程序与基线输入集
- **重构程序**：`native_ledger_rebuild.py`
  - 路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z/native_ledger_rebuild.py`
  - SHA256：`8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8`（MATCH）
- **历史证据输入与 Proof**：
  - `daily-rebuild-input.json`: SHA256 `e8637ab4c2ec6165454f8d3d885e8670dcbce1cc44f2d8aece1107c7f909cec7`
  - `daily-bootstrap-proof.json`: SHA256 `dc3ffa651f09afc31ec198ce2ebccf0f782dc83b63eeb48374c17294922829b7`，逻辑 proof_sha256: `7d36f1a2251328b81296af2ebe3726d565eb7ab715d4395037448513125fc461`

完整输入源清单详见：[`INPUT-SOURCES-MANIFEST`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/INPUT-SOURCES-MANIFEST)。

---

## 4. 离线副本路径映射实测（测试记录与结果）

依据指令第 4 条，为验证真实 11 行账本 `rh-native-wei-ledger.jsonl`（`b1a09072...`）自身的自洽性与依赖加载行为，进行了两组实测：

### 实测 A：直接本地只读加载（未映射模式）
- **执行命令与代码**：见 [`commands/cmd02_offline_mapping_test.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/commands/cmd02_offline_mapping_test.json) 中的 Test A。
- **实测结果**：抛出预期阻断异常：
  ```
  GateError: NOT_SUBMITTED_EVIDENCE_SOURCE_MISSING
  ```
- **根因分析**：生产账本 seq 5 与 seq 8 记录了实盘节点的绝对路径（`/home/ubuntu/ohio_research/...`）。本地 Mac 工作区在无映射时，因路径不存在而安全闭环失败。

### 实测 B：离线副本路径映射只读测试（只读重定向原 SHA 真实原件）
- **执行命令与代码**：见 [`commands/cmd02_offline_mapping_test.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/commands/cmd02_offline_mapping_test.json) 中的 Test B。
- **说明**：此映射仅作用于进程内只读重定向至已下载且 SHA256 100% 吻合的原件，**未修改生产账本任何一个字节，不将映射作为生产证明**。
- **实测结果**：`NativeWeiLedger._load(allow_pending=True)` **完全通过**！
  - `events_count`: 11
  - `last_proof_day`: `"2026-10-15"`
  - `last_proof_sha256`: `"60ad5b4dc7c5e77b0db0683c345f3f21557004be2e81e4648c22b8d4c642cc5b"`
  - `covered_through_nonce`: 318
  - `next_nonce`: 320
  - `daily_spent_wei`: `{"2026-10-15": 70145101650000, "2026-10-16": 665544816000}`
  - `envelope_spent_wei`: 70810646466000
  - `pending_reservations`: `{}`
  - `unknown`: False
- **实盘原机对比验证**：直接在 Ohio 实盘节点以只读 Python 调用 `_load(allow_pending=True)`，输出完全一致，证实该账本在原始环境下是完整有效闭合的。

---

## 5. 冻结原程序重构与 BootstrapProof.load 实测

### 实测 1：原程序对基线输入集（t464）的 Rebuild 执行
- **执行命令**：
  ```bash
  python3 /Volumes/My\ Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z/native_ledger_rebuild.py \
    --input /Volumes/My\ Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t464-smoke-readonly-complete-inputs-20261016T110531Z/stage/package/bootstrap-evidence/daily-rebuild-input.json \
    --output /Volumes/My\ Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/proof-rebuild-attempt/rebuilt-t464-proof.json
  ```
- **Return Code**：0
- **Stdout**：
  ```json
  {"program_sha256": "8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8", "proof_sha256": "7d36f1a2251328b81296af2ebe3726d565eb7ab715d4395037448513125fc461", "rpc_count": 0, "status": "PROOF_WRITTEN"}
  ```
- **输出文件 SHA256**：`dc3ffa651f09afc31ec198ce2ebccf0f782dc83b63eeb48374c17294922829b7`
- **结论**：完美复现了指令指出的 `dc3f` 文件哈希与 `7d36` 逻辑哈希。详细记录见 [`commands/cmd01_rebuild_t464.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/commands/cmd01_rebuild_t464.json)。

### 实测 2：原程序 BootstrapProof.load 校验
- **代码调用**：`native_wei.BootstrapProof.load(t464_evidence_dir)`
- **实测结果**：**PASS**
  - `proof_sha256`: `"7d36f1a2251328b81296af2ebe3726d565eb7ab715d4395037448513125fc461"`
  - `baseline_nonce`: 319, `covered_through_nonce`: 319
  - `previous_proof_sha256`: `"ab33225d085ce40ea1a503fefd19678e82d09d0075482ebaac487d7910529b9d"`
  - `daily_rebuilt`: True
- 详细记录见 [`commands/cmd04_bootstrap_proof_load.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/commands/cmd04_bootstrap_proof_load.json)。

---

## 6. 当日 Proof 构建尝试与精确阻断根因分析（已采/剩缺/为何）

在尝试将 seq 10 真实上链交易 raw RPC 装配入 `native_ledger_rebuild.py` 生成覆盖 nonce 320 的当日 proof 时，原程序实测精确抛出错误，揭示了以下深层次阻断：

### 1. 已采与剩缺分析
- **已采项**：
  - seq 10 的 `eth_getTransactionReceipt`（`rpc-044`）
  - seq 10 的 `eth_getTransactionByHash`（`rpc-045`）
  - seq 10 的 `eth_getBlockByNumber`（`rpc-046`，block 90160518）
  - 当日 00:00 UTC 的日界前置块与首块（89635594 / 89635595）
  - 历史闭合日 Proof 链（2026-10-14 `ed6b...` 与 2026-10-15 `ab33...`）
- **剩缺项**：
  - 高度钉住的最新 nonce 查询：`eth_getTransactionCount(EOA, hex(head_n))`
  - 高度钉住的最新 balance 查询：`eth_getBalance(EOA, hex(head_n))`
- **为何阻断（原程序实际报错）**：
  实盘当时保存的最新 RPC（`rpc-058` / `rpc-060`）是使用参数 `[EOA, 'latest']` 请求的。当送入 `native_ledger_rebuild.py` 时，原程序在第 118 行严格检查：
  ```python
  n_latest = hx(verify_record(rec('nonce_latest'), method='eth_getTransactionCount', params=[EOA, hex(head_n)]))
  ```
  因为 `req.get('params') != [EOA, hex(head_n)]`，`verify_record` 直接抛出：
  ```
  ValueError: RPC_PARAMS_MISMATCH
  ```
  依据“禁止改字段去凑 current nonce 320，0 假造 proof”的原则，不能手工篡改请求参数。

### 2. 新旧 Proof 核心差异与 previous_proof 链条断裂（`60ad` vs `ab33`）
这是本任务发现的**重大系统性差异**：
- **旧 Proof（7d36）**：
  - `baseline_nonce`: 319, `covered_through_nonce`: 319
  - `previous_proof_sha256`: `ab33225d085ce40ea1a503fefd19678e82d09d0075482ebaac487d7910529b9d`
- **真实 11 行账本 Genesis（Line 0）**：
  - `daily_proof_sha256`: `60ad5b4dc7c5e77b0db0683c345f3f21557004be2e81e4648c22b8d4c642cc5b`
  - `daily_proof_previous_sha256`: `81323301c7107acadcaf68cdda47800e7eda43f3c9a2d360a7771b4fecba74c0`
- **冲突根因**：
  原程序 `native_ledger_rebuild.py` 在重构今日 proof 时，强制继承 `prior_daily_proofs` 中最后一个闭合日（2026-10-15）重构出的 proof 摘要作为今日 proof 的 `previous_proof_sha256`。由于输入集中 2026-10-15 闭合日产出的是 `ab33...`，因此任何由原程序产出的今日 proof，其 `previous_proof_sha256` 必定为 `ab33...`！
  但是，真实生产账本当前的 `last_proof_sha256` 却是 `60ad...`。
  当通过原程序的 `NativeWeiLedger.apply_daily_proof` 试图应用 proof 时，代码执行：
  ```python
  if proof.previous_proof_sha256 != state['last_proof_sha256']:
      raise GateError('DAILY_PROOF_CHAIN_OR_CARRY_INVALID')
  ```
  **因为 `ab33 != 60ad`，原程序会立即拒绝该 Proof！** 这证实了旧 proof 证据集的历史前驱链与生产账本 genesis 绑定的前驱链存在语义分支，不可混淆。

---

## 7. R3 严格 Proof 闸实测结果与精准阻断报告

对 R3 冻结候选（`candidate-r3-native62241-20261016T145619Z`）的严格 proof 闸（`require_current_native_daily_proof`）及账本解析函数进行实测，记录见 [`commands/cmd03_r3_gate_test.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z/commands/cmd03_r3_gate_test.json)。

实测暴露出**三重精确阻断**：

### 阻断 1：账本结算标志 Schema 冲突（前置崩溃）
- **触发点**：`arb_runtime_adapter.py` 第 630 行：
  ```python
  if type(event.get("reverted")) is not bool or type(event.get("net_loss")) is not bool:
      raise GateFailure("NATIVE_LEDGER_SETTLEMENT_FLAGS_INVALID")
  ```
- **实测结果**：真实 11 行账本在 seq 2 和 seq 10 的 `settle` 事件中，完全没有 `net_loss` 字段（仅有 `reverted` 字段）。
- **抛出异常**：
  ```
  arb_runtime_adapter.GateFailure: NATIVE_LEDGER_SETTLEMENT_FLAGS_INVALID
  ```
- **影响**：真实生产账本甚至无法通过 R3 的第一道静态加载验证！

### 阻断 2：当日 Proof 未就绪（`NATIVE_LEDGER_CURRENT_DAY_PROOF_NOT_READY`）
- **触发点**：`arb_runtime_adapter.py` 第 660 行：
  ```python
  def require_current_native_daily_proof(state: LedgerState, current_day: str) -> None:
      if state.last_proof_day != current_day:
          raise GateFailure("NATIVE_LEDGER_CURRENT_DAY_PROOF_NOT_READY")
  ```
- **实测结果**：真实 11 行账本内未写入 `daily_proof` 事件。重放后的 `state.last_proof_day` 始终停留在 genesis 的 `"2026-10-15"`。当在今日（`"2026-10-16"`）运行时，由于 `"2026-10-15" != "2026-10-16"`，严格抛出：
  ```
  arb_runtime_adapter.GateFailure: NATIVE_LEDGER_CURRENT_DAY_PROOF_NOT_READY
  ```

### 阻断 3：覆盖 Nonce 陈旧（`NATIVE_LEDGER_DAILY_PROOF_STALE_NONCE`）
- **触发点**：`arb_runtime_adapter.py` 第 662 行：
  ```python
  if state.proof_covered_through_nonce != state.next_nonce:
      raise GateFailure("NATIVE_LEDGER_DAILY_PROOF_STALE_NONCE")
  ```
- **实测结果**：在真实账本中，`state.proof_covered_through_nonce` 停留在 genesis 的 318（即便是旧 7d36 proof 也仅为 319），而真实交易已经推进 `state.next_nonce` 至 320。因为 `318 != 320`（且 `319 != 320`），严格抛出：
  ```
  arb_runtime_adapter.GateFailure: NATIVE_LEDGER_DAILY_PROOF_STALE_NONCE
  ```

---

## 8. 结论与所需一级授权/语义裁决

依据指令第 5 条要求，明确报告：**当前状态判定为 NOT_READY**。

### 核心结论：
1. **不能假造 Proof 就绪**：在生产账本未写入合格的 `daily_proof` 事件之前，真实 11 行账本在物理和逻辑上**不可能兼容** R3 的严格 proof 闸。
2. **本单无权写账**：本单仅获只读采集和离线验证授权，不授权修改账本，因此绝不擅自向生产账本追加事件。
3. **不能改钱代码或放宽闸门**：不得通过删除 R3 闸门、修改 `require_current_native_daily_proof`、或向账本注入合成 events 来求过。

### 所需用户 / 一级授权 / 语义裁决项：
1. **前驱 Proof 链决议（`60ad` vs `ab33`）**：
   - 生产账本 genesis 锁定了 `60ad...`，而外部重构输入集继承了 `ab33...`。需一级授权确定是否提供包含 `60ad...` 的闭合日输入原证，或者进行链式一致性裁决。
2. **R3 Settle Schema 修复裁决（`net_loss` 字段）**：
   - R3 `arb_runtime_adapter.py` 强制要求 `net_loss` 为 `bool`，但生产账本（`rh-native-wei-ledger/v2`）原件中并无此字段。需确定是修复 R3 adapter 的解析兼容性（允许缺失时默认为 False，如原生 `native_wei.py` 所做），还是需要其他裁决。
3. **生产账本写入 daily_proof 授权**：
   - 当上述前驱链路与钉住高度 raw RPC 完备后，需在一级生产执行授权下，通过持有钱包锁的合法流程，向生产账本追加正式的 `daily_proof` 事件，方可解除 `NATIVE_LEDGER_CURRENT_DAY_PROOF_NOT_READY` 及 `NATIVE_LEDGER_DAILY_PROOF_STALE_NONCE` 闸门。
