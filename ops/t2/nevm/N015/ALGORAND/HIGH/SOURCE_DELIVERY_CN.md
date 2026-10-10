# N015 ALGORAND 任务交付说明 (v2 High)

## 1. Git 状态与提交分支
- **分支**：`nevm/n015-algorand`
- **最新 Commit**：`cd0269d336c05f78024bb5c0ff77bfed09298361`
- **工作目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-algorand`
- **数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ALGORAND/20261010T204320Z-high` (旧缓存 `20261010T204320Z` 严格只读冻结；新数据目录 < 10MB，严格 <= 2GB)

## 2. v2 失败证据与判据修复清单
1. **Gross 出/入分离与 Native Fee 独立核算**：
   - 彻底修复 `fees subtracted from ALGO before len(nonzero assets)==1 rejects profitable ASA cycle paying native fees`；
   - 对每个参与账户独立核算 `gross_out` 与 `gross_in`；交易原生手续费记录在 `fee_cost_microalgo`，在闭环识别判定后作为执行成本扣减，不再阻断 ASA 闭环。
2. **同一资产 A 先付出又收回的独立证明**：
   - 强制校验 `gross_spent > 0` 且 `gross_recovered > gross_spent`，普通赠与或单向流入因 `gross_spent == 0` 被精准排除。
3. **全递归 Inner-txns 遍历与真实 DEX Swap 证据**：
   - 彻底修复 inner 只遍历一层的缺陷，递归遍历所有嵌套子交易（25 组展开共 110 笔交易，包含 60 笔嵌套 inner-txns）；
   - DEX Swap 判定要求结合 app-id、方法名参数（如 "swap"、"fixed-input"）与真实资金转移/日志证据，单纯 app-id 出现不计入。
4. **抽样分母真实生成与 UNKNOWN 状态**：
   - 纠正此前“理论 53 rounds 覆盖 4.07%”的表述；真实分母为实际获取并递归解构的 25 个 DEX 交易组；
   - 因属于定向深挖而非全网 round 无偏扫描，定向样本未检出套利不代表全网为 0，严格循环笔数与可达净利标记为 `UNKNOWN`（驳回原先声称严格 0）。
5. **受益人所有权判定**：
   - 不再盲猜首行 sender；对内部合约/金库地址获益与外部签名者分离的交易，因跨账户所有权未证实（ownership unproven）予以排除。
6. **显式合成用例覆盖**：
   - 包含 1 个 ASA 盈利闭环+native fee 正例，以及普通赠与、错 owner、中间库存未平仓、单 DEX 换汇 4 个负例，全部变量驱动断言。

## 3. 交付产物路径清单
1. **测试与普查工具**：
   - `tools/onchain_research/n015_algorand_engine.py`（全递归交易解构、真实 DEX swap 识别、出入流向核算与闭环判定核心引擎）
   - `tools/onchain_research/n015_algorand_synthetics.py`（5 个显式合成用例）
   - `tools/onchain_research/n015_algorand_census.py`（端点审计、窗口计量、组分析与数据导出）
   - `tools/onchain_research/n015_algorand_verify_candidates.py`（本地下载样本解析脚本）
   - `tools/onchain_research/n015_algorand_assert_test.py`（自动化测试套件：原始 SHA、合成用例、真实 3 样本断言、结果校验，退出码 0）
2. **研究报告**：
   - `docs/onchain-research/nevm/N015_ALGORAND_CN.md`（<= 40 行简报，实际 22 行）
3. **结构化产物**：
   - `ops/t2/nevm/N015/ALGORAND/RESULT.json`（结构化数字、scope、UNKNOWN、公式、SHA、端点）
   - `ops/t2/nevm/N015/ALGORAND/PROPOSED_ROW.json`（N003 拟新增行）
   - `ops/t2/nevm/N015/ALGORAND/DELIVERY_CN.md`（本交付说明）

## 4. 测试命令与实际输出
- **执行命令**：`python3 tools/onchain_research/n015_algorand_assert_test.py`
- **实际输出**：
```
=== Test 1: Raw Files & SHA256 Integrity ===
PASS: DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ.json.gz (raw_sha=1c799a9550a3a4c1..., gz_sha=a9a25cb38e1f3911...)
PASS: UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q.json.gz (raw_sha=2a944f71f2cc87ec..., gz_sha=fc5192338f87b6e7...)
PASS: ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA.json.gz (raw_sha=90c0982b6b824e78..., gz_sha=6a62eb3d3c345a09...)

=== Test 2: Explicit Synthetic Cases Validation ===
PASS: Synthetic Positive Case (ASA cycle + native fee accepted, profit +10, fee 2000)
PASS: Synthetic Negative Plain Gift (Rejected: gross spent = 0)
PASS: Synthetic Negative Wrong Owner (Rejected: beneficiary ownership unproven)
PASS: Synthetic Negative Intermediate Inventory Leak (Rejected: intermediate asset delta non-zero)
PASS: Synthetic Negative Single DEX (Rejected: DEX swap count 1 < 2)

=== Test 3: Independent Business Assertions on 3 Real Samples ===
PASS: Candidate 1 Group (Tinyman V2 single swap: 13,107,200 ASA_1284444444 -> 28,114 microALGO, DEX swaps=1 < 2)
PASS: Candidate 2 Group (Deflex Router cross-asset trade: 10,000,000 USDC -> 10,350,712 EURD, not cyclic)
PASS: Candidate 3 Group (3-hop Tinyman route: internal vault 6UQON... +2,703 USDC, fee 14,000 microALGO, ownership unproven)

=== Test 4: RESULT.json & PROPOSED_ROW.json Validation ===
PASS: RESULT.json and PROPOSED_ROW.json verified.

ALL 4 TESTS PASSED (EXIT CODE 0).
```

## 5. 浏览器复核链接与 3 真实样本复核
- **例 1**：`DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ` (Group: `SzYrYAvA7bTOkvwV7ikzg2NfOmweZEe-OeL9GjrS4R4.json.gz`)
  - Allo: https://allo.info/tx/DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ
  - Pera: https://explorer.perawallet.app/tx/DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ
  - 判定：Tinyman V2 单笔兑换，付出 13,107,200 ASA 1284444444 收回 28,114 microALGO，非循环。
- **例 2**：`UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q` (Group: `Am0_tNWOFJLMPJXBRxc6pl05SJcZ2SWDnbXNPa2HkJU.json.gz`)
  - Allo: https://allo.info/tx/UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q
  - Pera: https://explorer.perawallet.app/tx/UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q
  - 判定：Deflex Router 单向拆单换汇，付出 10,000,000 USDC 最终收回 10,350,712 EURD，非同资产闭环。
- **例 3**：`ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA` (Group: `mGyatoK30RV_a6TzhtRUcr8mWKqMenJseGv6nJVhx3s.json.gz`)
  - Allo: https://allo.info/tx/ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA
  - Pera: https://explorer.perawallet.app/tx/ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA
  - 判定：3 跳路由组（31566704 -> 2200000000 -> 3334160924 -> 31566704）。内部金库 `6UQON...` 投入 746,371 USDC 收回 749,074 USDC（净增 2,703 USDC，中间资产净变动 EXACTLY 0）。但外部发起人 `V6AO...` 支出 14,000 microALGO 手续费（约 $0.0028），外部签名者与内部金库所有权未证实（ownership unproven），且抵扣手续费后净利微负（$-0.0001$），未构成已证套利。
