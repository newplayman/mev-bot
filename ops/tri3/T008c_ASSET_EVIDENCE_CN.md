> 二级验收更正：下文 worker 原报告为原始交付记录，任何原裁决措辞不作最终结论。T008a 的费率→tickSpacing表（含2500→50）仅是条件几何假设，未经本批链上认证；最近可初始化边界也不代表实际已初始化tick。Swap事件L不能排除后续Mint/Burn，实际有限执行EV全部UNKNOWN，文件存在不能变成证明。T008c没有资产源码输入，已证候选0不是已证路线不存在；38个周期资产保持UNKNOWN。T008d实际最多20次RPC（含初末head），只有初末head，未逐调用测head/未做重组核对；块头缺失不算可读，1s/90s预算不可放宽。实际结果与主验见artifacts/ops/t2/census/REPORT-T008*.md。

# T008 资产层证据与 LST/Vault 转换假设审计报告 (T008c_ASSET_EVIDENCE_CN)

## 1. 审计概述与数据源 Provenance

- **Basis 输入文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl`
- **Basis 文件 SHA-256**: `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1`
- **Receipts 输入文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_top50_receipts_complete.jsonl`
- **Receipts 文件 SHA-256**: `27f5750f09adf95056b2e0c7d92d6e08883e91a7e8f0c16bde18c5f808ab5419`
- **Manifest 输入文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_sample_manifest.json`
- **Manifest 文件 SHA-256**: `de7aacf56a0579c6bf765e5188aca77590267ac1200ea0ffc9acbd7d82e9ee0b`
- **已验证源码清单**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/manifest.json`
- **TOP 50 审计交易总数**: 50 笔
- **涉及独立周期代币数 (Cycle Tokens)**: 38 个
- **回执全部日志发射者数 (Log Emitters)**: 63 个
- **Transfer 事件发射代币数**: 22 个
- **Transfer 涉及地址数 (Mentions From/To)**: 65 个
- **Transfer 事件总数**: 196 次
- **含 FlashLoan 事件交易数**: 0 笔
- **已验证合约总数**: 10 个
- **已验证具备 Vault/ERC4626 接口合约数**: 0 个

---

## 2. 判据执行结论 (Dynamic Numerical Verdict)

> **裁决代码**: `NEGATIVE_LST_CONVERSION_UNPROVEN`
>
> **总裁决陈述**: 结论为负（符合当前数据证据预期）：在 TOP 50 涉及的 38 个独立代币中，经链上已验证源码核验证实具备 ERC4626/Vault 接口的合约数量为 0（差值 -38 个）；所有 38 个代币均缺乏可信 LST/Vault 证明，维持 UNVERIFIED 状态。
>
> **重叠算力说明**: 前 10 候选资产关联净利朴素和为 $2082.5059，交易去重并集净利为 $901.8165，重叠超额差值为 $1180.6894（禁止重复累加）。
>
> **机制区分说明**: 回执中观测到 FlashLoan 相关事件交易 0 笔，根据借还平衡判据，FlashLoan 事件证实临时借贷流动性，与 LST 长期份额持有/折算机制差异数非零（差值 0 笔），不可混淆。

---

## 3. 资产清点原则与假设检验 (Asset Inventory Principles)

本审计严格恪守链上第一性原理与客观可证事实：
1. **Token Address != Asset Identity (代币地址不等于资产身份)**：
   - 链上代币地址仅为 20 字节十六进制标识符，不自带经济学语义或发行人信誉。
   - 即使是已知的 ETH 零地址（`0x0000000000000000000000000000000000000000`）或 WETH symbol，在没有经过链上 verified ABI/源码证实前，统一判定为 `UNSUPPORTED` / `UNVERIFIED`，严禁主观推定。
2. **严禁子字符串推断 (No Substring Names as LST)**：
   - 严禁通过合约符号或名称中的 "stETH", "wstETH", "ezETH", "vault", "yv" 等子字符串直接判定为 LST 或 Vault。
   - 仅当且仅当提供了 `verified_source` 且其 ABI 明确具备 ERC-4626 转换接口时，才允许标记为 `LIKELY_VAULT_CANDIDATE`。
   - 当前实际数据中：已验证具备 Vault 接口的合约数量确凿为 **0**。结论为负，不予粉饰。

---

## 4. TOP 10 候选资产优先级与重叠核算 (Asset Prioritization & Overlap Accounting)

各代币因参与同一交易而共享净利，关联净利直接累加将造成严重虚增，必须进行去重并集核算：

| 排名 | 候选代币地址 (Token Address) | 关联交易数 | 关联净利总和 ($) | 验证状态 (Verification Status) | 判定原因 (Status Reason) |
|---|---|---|---|---|---|
| 1 | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 49 | $893.9494 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 2 | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 17 | $369.6880 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 3 | `0x0000000000000000000000000000000000000000` | 14 | $262.6664 | `UNSUPPORTED_ETH_ZERO_ADDRESS` | NATIVE_ASSET_LACKS_ONCHAIN_CONTRACT_ABI |
| 4 | `0xbc4dac09ddf9e9131c97902dd3d33fda3c665a92` | 1 | $131.7055 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 5 | `0x0f94a628a05a86bf2df6bebf8150132b27e6c9b4` | 2 | $112.3747 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 6 | `0x2e8c31162b855a2ffa90f6f8634643ad6f111e18` | 8 | $93.5590 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 7 | `0x94641b97010608c3827fb058074889f19868ff33` | 2 | $69.0874 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 8 | `0x020bfc650a365f8bb26819deaabf3e21291018b4` | 4 | $59.0448 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 9 | `0x39dbed3a2bd333467115de45665cc57f813c4571` | 4 | $47.4927 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |
| 10 | `0xd5f1afea47b1a9eab414d2ee740cf1d6d039e725` | 3 | $42.9380 | `UNVERIFIED_ASSET_IDENTITY` | ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI |

### 集中度与重复统计核算 (Double Sum Strict Audit)

- **前 10 候选资产关联净利朴素和 (Naive Sum)**: $2082.5059
- **前 10 候选对应交易去重并集净利 (Union Net)**: $901.8165
- **重叠重复统计超额值 (Double Count Excess)**: $1180.6894
- **重叠超额比例 (Excess Ratio)**: 130.92%
- **判据退化状态**: `NORMAL` (原因: 无)

> [!WARNING]
> 关联净利朴素和 ($2082.5059) 与真实并集净利 ($901.8165) 存在 $1180.6894 的差值。
> 任何试图将各代币关联净利直接求和的行为均构成严重重复计算，必须予以隔离与警告。

---

## 5. 机制区分证明体系 (Disambiguation Proof Framework)

为彻底杜绝机制混淆，必须依据链上状态、事件与接口严格区分四类资产机制：

| 机制类型 | 链上定义 | 所需事件/Getter 证明 | 区分判定标准 (Disambiguation Proof) |
|---|---|---|---|
| `FLASH_LOAN` | 单交易内借出并归还的临时流动性 | `FlashLoan` / `Flash` 事件 | 净库存变动为 0 或扣除手续费，无长期持有的份额 |
| `VAULT_SHARE_ERC4626` | 具备基础资产兑换率的标准收益金库 | `asset()`, `convertToAssets()`, `totalAssets()` | 汇率动态浮动且有底层 asset() 映射，支持 deposit/redeem |
| `REBASING_TOKEN` | 周期性无需转账动态调整余额的代币 | `sharesOf()`, `getPooledEthByShares()` | 余额变化来自全局 rebase epoch，非局部 Transfer 事件 |
| `PURE_WRAPPER` | 原生资产 1:1 规范包装兑换 | `deposit() payable`, `withdraw(uint256)` | 静态 1.0000 汇率，零收益累积，单向/双向等价转换 |

---

## 6. 候选资产静态调用计划 (Static Getter eth_call Plan)

> [!IMPORTANT]
> 严禁在无已验证 ABI 或线上测试前发起未经验证的投机性 RPC 调用。
> 缺乏 ABI 的候选地址统一标记为 `UNVERIFIED_DO_NOT_DISPATCH`。

针对 ERC-4626 金库候选资产，静态计划调用的标准选择器如下：
- `asset()`: `0x38d52e0f`
- `totalAssets()`: `0x01e86348`
- `convertToAssets(uint256)`: `0x07a2d10f`
- `convertToShares(uint256)`: `0xc6e6f592`
- `decimals()`: `0x313ce567`

| 候选代币地址 | 调度状态 (Dispatch Status) | 规划调用 (Planned Calls) | 处置说明 |
|---|---|---|---|
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0x0000000000000000000000000000000000000000` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | ZERO_ADDRESS_CANNOT_RECEIVE_STATIC_GETTER_CALL |
| `0xbc4dac09ddf9e9131c97902dd3d33fda3c665a92` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0x0f94a628a05a86bf2df6bebf8150132b27e6c9b4` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0x2e8c31162b855a2ffa90f6f8634643ad6f111e18` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0x94641b97010608c3827fb058074889f19868ff33` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0x020bfc650a365f8bb26819deaabf3e21291018b4` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0x39dbed3a2bd333467115de45665cc57f813c4571` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |
| `0xd5f1afea47b1a9eab414d2ee740cf1d6d039e725` | `UNVERIFIED_DO_NOT_DISPATCH` | 0 个静态 getter | MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH |

---

## 7. 单位/汇率折算边界条件 (Rate Conversion Boundaries)

折算率与单位比较必须同时满足三项前置条件，否则严格报告无法折算：
1. **代币精度 (Decimals)**：必须具备链上已证实的小数位数；
2. **底层资产价格 (Underlying Price)**：必须具备可靠的同期价格预言机报价；
3. **有限可执行折算函数 (Finite Executable Conversion)**：必须具备有效的转换接口与确定性汇率证明。

若缺少任一条件，系统严格输出：`无法折算，原因是 X`，严禁虚构净利折算。
若未在链上回执 logs 中观测到实际兑换路径，严格判定为 `NO_ROUTE_FALSIFICATION`，禁止捏造路径。
