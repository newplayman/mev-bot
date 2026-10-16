# T266 SMOKE材料闭合（第二轮）结项报告

## 一、概述与执行原则

本轮（T266）为 SMOKE 材料闭合工作的第 2 次执行。作为材料作者，本轮严格遵循以下硬性原则：
1. **0 真实签名 / 0 广播 / 0 越权**：不加载生产私钥，不执行交易签名与广播，不篡改冻结代码判据；
2. **严防破坏与覆盖**：绝对禁止 `rm`、`unlink`、`shutil.rmtree` 等文件删除操作，全部产物输出至唯一新目录 [`evidence-20261015T200751Z`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z)；
3. **真实证据链闭合**：拒绝以信任根文档代替 Gas 证据，拒绝伪造审查人签名（ACCEPT），逐项查证底层原始 JSON-RPC 响应与链上状态，针对第 1 次交付遗留的 6 大确认缺口实现彻底对账与规范化闭合。

---

## 二、六大已确认缺口深度查证与闭合论证

### 1. 缺口 1：[`asset-plan.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/asset-plan.json) 空腿早退债务边界证明与 `complete=true` 候选

#### 1.1 现状与问题分析
在第 1 轮材料中，`asset-plan.json` 被标记为 `complete: false`。然而在原生冻结代码 [`early_smoke.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t045-f1f2f5-luna-20261015T181400Z/evidence-20261015T181400Z/candidate/early_smoke.py#L248-L254) 中：
```python
class StageAssets:
    def load(self) -> dict:
        d = json.loads(self.path.read_text())
        if d.get('schema') != 'rh-early-smoke-asset-probes/v1' or d.get('complete') is not True:
            raise SmokeBlocked('ASSET_PROBE_PLAN_NOT_COMPLETE')
```
若 `complete` 保持为 `false`，则 `StageAssets.load()` 将无条件阻断，导致后续协调器与准备流程完全不可达。将债务设置为空列表并不是“必须永远 false”的理由。

#### 1.2 权威合约可达分支与零债务数学证明
权威合约 [`ArbExecutorV3.sol`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t045-f1f2f5-luna-20261015T181400Z/evidence-20261015T181400Z/candidate/ArbExecutorV3.sol)（SHA256: `1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e`，runtime SHA256: `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`）：
- **入口函数**：`executeArbN(ArbPlanN calldata p)`（第 90-93 行）：
  ```solidity
  function executeArbN(ArbPlanN calldata p) external onlyOwner whenNotPaused nonReentrant {
      _validate(p);
      _execute(p);
  }
  ```
- **早退验证分支**：`_validate(p)`（第 133-135 行）：
  ```solidity
  function _validate(ArbPlanN calldata p) private view {
      uint256 n = p.legs.length;
      require(n >= 2 && n <= 4, "BAD_LEG_COUNT");
  ```
- **早退交易构造**：早退冒烟交易传入的 `p.legs` 为规范空数组（`n == 0`）。
- **不可达分支推导**：
  1. 合约执行在进入 `_validate` 的第 135 行时，因 `n == 0 < 2`，必然且无条件触发 `revert("BAD_LEG_COUNT")`；
  2. 第 92 行的 `_execute(p)` 永远无法被执行；
  3. 第 157 行的 `IMorphoBlueV3(MORPHO_BLUE).flashLoan` 永远不会被调用；
  4. 合约从未向 Morpho Blue 发起借贷，未接收闪电贷资金，未产生任何本金或利息偿还义务，在链上没有任何外部借贷协议的债务仓位。
- **监视项范围界定**：
  - `tokens`: `[0x0bd7d308f8e1639fab988df18a8011f41eacad73]`（WETH_ADDR）：监视合约自身持有的 WETH 余额，核实早退过程零代币转移；
  - `allowances`: `[{token: WETH, spender: MORPHO_BLUE (0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010)}]`：监视合约对 Morpho 的授权额度，核实未发生异常授权；
  - `debts`: `[]`：空列表具有充分的代码级与状态机可达性证明。

#### 1.3 交付结论
本轮交付具备完整证明的 [`asset-plan.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/asset-plan.json) 候选，标注 `complete: true`，供独立审查人复核并出具独审签署。作者严格声明此为材料候选，不假借已获独审。

---

### 2. 缺口 2：Gas 规则真实证据闭合与家庭自建节点只读采集

#### 2.1 现状与问题分析
原模板中的 `all_in_upper_gas_units: 120000` 与 `relation: "excludes_intrinsic"` 仅来自历史草稿，其 `relation_evidence_sha256` 曾使用信任根文档 SHA，缺乏可验证的真实链上或 trace 原件。

#### 2.2 历史家用 Trace 原件溯源
在仓库只读路径 `ops/c2/liq/rh-early-smoke-sender-20261014T215320Z-5366d389/historical-smoke-r2/raw/` 中查得历史真实 trace 原件：
- 文件：`rpc-16-debug_traceCall-response.json`（SHA256: `f1c36d906d7af285d27c50c99d868752c1ff0fb818bb808d8280903c28882502`）；
- 目标高度：区块 88659621；
- 观测数值：`gasUsed: "0x7fff"`（32,767 gas），`revertReason: "BAD_LEG_COUNT"`。

#### 2.3 家庭自建节点实盘只读采样（安全合规受控）
通过本地已建立的 SSH 隧道（家庭自建 `127.0.0.1:8547` 经 `d3-111-claude`，0 外部第三方 RPC，0 真实密钥/签名），运行严格白名单采集脚本 [`collect_chain_proofs.py`](file:///Users/bendu/.gemini/antigravity-cli/brain/d9a66988-7c83-4561-af4e-505fe17b7aa4/scratch/collect_chain_proofs.py)：
- **安全约束**：内置 Socket 拦截白名单（非 127.0.0.1:8547 即拒）、RPC 方法白名单、≤2 rps、预算调用 ≤24 次（实际执行 16 次）；
- **链 ID 验证**：`eth_chainId` 返回 `0x1237`（4663），节点同步状态 `eth_syncing: false`；
- **当前高度**：区块 89502850（Hash: `0x34a9f5a65a43227e68848dec9befa7d2efb62ce9c603d3a4b797d47430c54251`），`baseFee: 21706000` wei；
- **合约状态**：`eth_getCode` 长度 14,231 字节，SHA256 确切吻合 `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`；`owner` 确为 `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a`；`paused: false`；`locked: 1`；
- **`eth_estimateGas` 响应**：抛出预期的 `code: 3, message: "execution reverted: BAD_LEG_COUNT"`；
- **`eth_simulateV1` 真实响应**：
  - 文件：[`rpc-11-eth_simulateV1-response.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/chain_proofs/rpc-11-eth_simulateV1-response.json)；
  - 观测数值：`gasUsed: "0x800b"`（32,779 gas），`error: "execution reverted: BAD_LEG_COUNT"`；
- **NodeInterface L1 响应**：`l1_gas_units: 0`，`base_fee: 21722000`；
- **账户状态**：EOA Nonce 为 319，余额为 `1,798,090,000,727,195` wei。

#### 2.4 `relation = excludes_intrinsic` 语义与数值推导
1. **执行 Gas 观测**：`debug_traceCall`（32,767）与 `eth_simulateV1`（32,779）所统计的 `gasUsed` 为 EVM 解释器指令执行消耗，未包含交易打包入链的固有 Gas（Intrinsic Gas）；
2. **固有 Gas 计算**：早退 calldata 长度 260 字节（203 零字节，57 非零字节）：
   $$\text{intrinsic\_gas} = 21000 + 203 \times 4 + 57 \times 16 = 22,724$$
3. **全包 Gas 计算**：
   $$\text{all\_in\_gas\_units} = 32,779 + 22,724 + 0 = 55,503$$
4. **上限合理性**：规则设定 `all_in_upper_gas_units = 120,000`，提供约 2.16 倍安全余量。按公式 $\text{gas\_limit} = \lceil 120,000 \times 1.3 \rceil = 156,000$ 计算：
   $$\text{cost\_cap} = 156,000 \times (3 \times 21,706,000) = 10,158,408,000,000\text{ wei} \approx 1.016 \times 10^{13}\text{ wei}$$
   该费用远低于早退硬顶 $\text{smoke\_cap\_wei} = 3 \times 10^{13}$ wei，资金防线绝对安全。
5. **证据固化**：已将上述双向证明与推导生成不可篡改的证据文件 [`gas-relation-evidence.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-relation-evidence.json)，其实际封闭 SHA256 为：`07c25652b9d3a9ee990207f7bf0813033cdae4bad4e1552627c8a981bbaf8fa9`。

---

### 3. 缺口 3：真实 `GasPlan` 审查请求与模板解耦

#### 3.1 规则严守
依据双角色隔离铁律，材料作者严禁自签 `verdict: "ACCEPT"`，严禁假借旧审查或自造 PID/UUID/Git Commit。

#### 3.2 交付物组织
1. **[`gas-plan.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-plan.json)**：
   - 静态规约绑定字段完全对齐 candidate；
   - `relation_evidence_sha256` 准确绑定至 `07c25652b9d3a9ee990207f7bf0813033cdae4bad4e1552627c8a981bbaf8fa9`；
   - `gas_rules_sha256` 封闭哈希为：`6b469126932b7fe8a56e0090a1924c82d88a25d5184d9eb43229a63dc5bf8d32`；
   - `gas_bound_review_sha256` 显式设为 `null`，等待非作者出具独立审查后回填。
2. **[`GAS-REVIEW-REQUEST.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/GAS-REVIEW-REQUEST.json)**：正式向独立审查人提请非作者审查，附静态绑定参数与推导证明。
3. **[`gas-review-template.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-review-template.json)**：纯净的审查模板，仅保留代码规定的静态与元数据字段，绝不虚构执行环境字段。

---

### 4. 缺口 4：`deployment/cross` 逐字段回溯原 CREATE 真实原件

#### 4.1 原始凭据穿透
回溯主仓库原件目录 `ops/c2/liq/rh-create-closeout-family-evidence-20261015T155406Z`：
- **CREATE 交易 Hash**：`0xa4e4315cc20b2b6bc4bdf6d3eb253fbcdb1b90605fbf2a0aa5813a647ea93c1c`；
- **区块与时间**：高度 89340107，时间 `2026-10-15T15:50:06.141571+00:00`；
- **Nonce 演进**：CREATE 交易使用 Nonce 318，交易后账户 Nonce 确为 319（`0x13f`）；
- **真实扣减费用**：`gasUsed` 为 3,177,725，`effectiveGasPrice` 为 22,074,000 wei，精确计算得费用：
  $$\text{fee} = 3177725 \times 22074000 = 70,145,101,650,000\text{ wei}$$
- **原始证据 SHA**：
  - `t2-live-result.json`: `b2551adc5a5b7e4f6a92d421e9c62d2248dac817398bd359c334c351e562c391`
  - `result.json`: `e3c6ae4a136f5d25725c5fc071d3c30b7f6b1971c66ca6d6527521e69264c251`
  - `t2-pre-sign-proof.json`: `18f62bce58aaec2f7a25a39dd076c94664c734cc9cce142970043ad7efe03b9b`
  - `ledger-readonly-snapshot.jsonl`: `769e45f341475bab12e8da9d2f5cba87d7c57377abf36e102e6681106c5ae84e`
- **五大资金/Gas 帽分毫不改**：
  - `smoke_cap_wei`: $3 \times 10^{13}$ wei
  - `create_cap_wei`: $3 \times 10^{14}$ wei
  - `day_cap_wei`: $1 \times 10^{15}$ wei
  - `envelope_cap_wei`: $2 \times 10^{15}$ wei
  - `native_floor_wei`: $4 \times 10^{14}$ wei

#### 4.2 交付物固化
已将上述深层回溯凭据完整写入 [`create-closeout-archive.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/create-closeout-archive.json)（SHA256: `bc60e8e4396d4e5ec2c0f7c1ff7acd2c87efd5c4c667c57c9b2fe51c36f451ee`），并由 [`cross-sender-ledger.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/cross-sender-ledger.json) 绑定，完全满足 `provenance_class: "family_archive"` 规范。

---

### 5. 缺口 5：冻结函数离线 Schema 核验实跑原件

#### 5.1 零网络与零私钥环境执行
编写并实际执行离线核验脚本 [`offline-verification.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.py)，脚本注入底层 socket 拦截（任何联网调用抛出 `OFFLINE_NETWORK_BLOCKED`），0 私钥加载。

#### 5.2 真实执行结果（原件已留存）
- **Command**：[`offline-verification.command`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.command)
- **Exit Code**：`0`（记录于 [`offline-verification.exit`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.exit)）
- **Stdout**：[`offline-verification.stdout`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.stdout)
- **Stderr**：[`offline-verification.stderr`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.stderr)（0 报错）
- **逐项核验结果**：
  1. `SmokeBundle.verify()`：**PASS**（309 项 candidate 哈希完全一致）；
  2. `EarlySmokeCoordinator._load_deployment_address()`：**PASS**（成功解析部署地址 `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe`）；
  3. `CrossSenderLedger.verify()`：**PASS**（成功对账，`state = RECONCILED`）；
  4. `StageAssets.load()`：**PASS**（成功解析 `complete = True` 资产计划）；
  5. `GasPlan.evaluate()`：**EXPECTED_BLOCK**（准确触发防线拦截，抛出 `SmokeBlocked: GAS_BOUND_REVIEW_MISSING`，未通过 monkeypatch 作弊）；
  6. `18KeyBinding`：**COMPUTED_READY_FOR_LEVEL1_REVIEW**（准确计算 18 项材料绑定哈希，全量记录于 [`VERIFICATION-RUN.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/VERIFICATION-RUN.json)）。

---

### 6. 缺口 6：T257“同 CLI”合规规范与定稿流程

#### 6.1 R1 草稿问题斧正
在第 1 轮报告中，readonly 模式草案缺失 `--authorization`、`--key-file`、`--enable-live`，且虚构了不存在的本地路径 `~/.secrets/production.key`。这种差异违背了“同 CLI”原则。

#### 6.2 合规同 CLI 规范界定
1. **允许差异范围**：仅允许 `--mode`（`readonly` vs `live`）、`--out`（独立隔离输出目录）、`--ledger`、`--lock`（只读使用隔离临时路径，实盘使用指定路径）；
2. **绝对相同参数**：其余所有 argv 必须逐字完全一致；
3. **材料 SHA 强一致**：五大文件（qualification-manifest, gas-plan, asset-plan, deployment-evidence, cross-sender-ledger）的文件哈希必须逐位完全一致；
4. **真实密钥引用**：若运行实盘，密钥文件必须且仅能引用真实宿主机路径 `/home/ubuntu/rh/secrets/probe_key`，严禁在材料准备阶段读取其内容；
5. **职责边界**：命令最终定稿必须在材料审与真实预飞之后由 c2 完成，本材料阶段不越权伪造可执行原文。

---

## 三、交付物清单与哈希封闭

所有材料均已写入指定 OUT 目录：[`evidence-20261015T200751Z`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z)，且完整同步记录于控制目录日志中。

| 文件名 | 字节大小 | SHA256 | 核心说明 |
| :--- | :--- | :--- | :--- |
| [`asset-plan.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/asset-plan.json) | 310 | `acf8168769045b450b83755ab3743b74d517a9a4076214fd4b421a4d0d8c782a` | `complete: true` 候选规约与零债务边界证明 |
| [`gas-plan.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-plan.json) | 1,421 | `5669227b0765f389a8c0bd8c9bb0255817af4a06aa631375080e21b459bf05f9` | 真实 Gas 规则规约，绑定关系证据哈希，待独审 |
| [`gas-relation-evidence.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-relation-evidence.json) | 1,223 | `07c25652b9d3a9ee990207f7bf0813033cdae4bad4e1552627c8a981bbaf8fa9` | 历史家用 Trace 与当前实盘模拟双向 Gas 关系原件证据 |
| [`GAS-REVIEW-REQUEST.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/GAS-REVIEW-REQUEST.json) | 1,763 | `0027f6735508a3d5377045b8e998db4b830d9396da605f6390a1ca5d259fa1ae` | 面向独立审查人的非作者正式评审请求 |
| [`gas-review-template.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-review-template.json) | 1,029 | `971ef286395dc4813589b21f37e42d87e0237ca5e4fcb5f8ea55562d9894e2a8` | 严格符合 Schema 字段的无假数据审查模板 |
| [`deployment-evidence.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/deployment-evidence.json) | 544 | `6390cbb885e7c968502730b122a0bb0e4c711394302923fa8ce5b686403cdc6f` | 生产部署证据（与实盘链上采样完全吻合） |
| [`cross-sender-ledger.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/cross-sender-ledger.json) | 538 | `e5bc6e864c7e60055104a3e8783e74e60155b9e8a7ea3911dd7be77fe2660d29` | 跨发送端对账规约（绑定回溯归档文件） |
| [`create-closeout-archive.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/create-closeout-archive.json) | 1,518 | `bc60e8e4396d4e5ec2c0f7c1ff7acd2c87efd5c4c667c57c9b2fe51c36f451ee` | 穿透底层 Raw RPC 凭证与费用回溯的归档文件 |
| [`KEY-DIFF.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/KEY-DIFF.json) | 2,757 | `90cf72dc06ec4d96a66dc104b281f5c6b757e283ee9aa0df467c69993e36e147` | R1 vs R2 逐键对比与缺口修复记录 |
| [`INPUT-REQUEST.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/INPUT-REQUEST.json) | 2,058 | `3f99052be1bb3cf19d45479549f48108fcff38470bc6504b8cefa7c585bf2d88` | 最小请求与外部行动清单 |
| [`MATERIAL-INDEX.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/MATERIAL-INDEX.json) | 3,365 | `a84cb324b1d6e1fae92976c66914b4369e96f2eb559eb91cf4fb296df442a5c3` | 全材料索引与哈希元数据表 |
| [`VERIFICATION-RUN.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/VERIFICATION-RUN.json) | 3,212 | `d8ce56cf62e08e67f0f6222b3145fcb8c381c15b15be68ee69bc74a357f61b0c` | 离线执行与 18 键绑定哈希计算报告 |
| [`offline-verification.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.py) | 5,491 | `c8e05ad9895e7b233959bc2cb4e6f4770ce6be237a36cb48d374465b5ec1e66c` | 离线核验执行脚本（含 Socket 拦截） |
| [`offline-verification.command`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.command) | 129 | `e6822c1ef49d03d3ef512df88d0113c19d45452f4166299b90c74fb93574d3d7` | 离线核验真实执行命令原件 |
| [`offline-verification.stdout`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.stdout) | 2,423 | `2d46e3989c4d9b4b087a324835697d021cbe8d2035ce675c91f6c4be0f0980ff` | 离线核验标准输出原件（含预期阻断记录） |
| [`offline-verification.stderr`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.stderr) | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | 离线核验错误输出原件（0 异常） |
| [`offline-verification.exit`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/offline-verification.exit) | 2 | `26ab0db90d72e28ad0ba1e22ee510510e6c867f41144c6dd4a141d6729ec7270` | 离线核验退出状态码原件（退出码 0） |
| [`chain_proofs/chain-proof-summary.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/chain_proofs/chain-proof-summary.json) | 6,554 | `85e8a7190de6bf1ef25890e1c0c282eb185dc2463e27303e3a9c687f17b68625` | 家庭自建节点实盘只读采样总摘要 |

---

## 四、后续推进路径与交接建议

1. **独立 Gas 审查（Reviewer）**：
   - 非作者审查人依据 [`GAS-REVIEW-REQUEST.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/GAS-REVIEW-REQUEST.json) 与 [`gas-relation-evidence.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-relation-evidence.json) 复核静态规则与固有 Gas 关系；
   - 填写 [`gas-review-template.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/gas-review-template.json) 中的元数据，签出 `verdict: "ACCEPT"`，生成 `gas-review.json` 并重绑定至 `gas-plan.json` 的 `gas_bound_review_sha256`。
2. **独立资产审查（Reviewer）**：
   - 复核 [`asset-plan.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/asset-plan.json) 的空腿早退边界证明，签署确认 `complete: true`。
3. **一级审查与 18 键 Qualification 签署（Tier 1）**：
   - 在上述两大材料审查闭合后，一级审查人依据 [`VERIFICATION-RUN.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-smoke-material-r2-20261015T200751Z/evidence-20261015T200751Z/VERIFICATION-RUN.json) 中完整计算出的 18 键材料哈希出具 Level 1 签署，生成完整的 `qualification-manifest.json`。
4. **命令定稿与预飞（C2）**：
   - c2 基于本报告规范定稿双模式“同 CLI”命令，绑定真实密钥引用 `/home/ubuntu/rh/secrets/probe_key`，推进后续无网络风险的准实盘只读预飞。
