# N015 ALGORAND 任务交付说明

## 1. Git 状态与提交分支
- **分支**：`nevm/n015-algorand`
- **工作目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-algorand`
- **数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ALGORAND/20261010T204320Z` (容量 < 10MB，严格 <= 2GB)

## 2. 交付产物路径清单
1. **测试与普查工具**：
   - `tools/onchain_research/n015_algorand_census.py`（端点探测、窗口计量、组分析与数据导出）
   - `tools/onchain_research/n015_algorand_verify_candidates.py`（本地下载样本解析脚本）
   - `tools/onchain_research/n015_algorand_assert_test.py`（3笔独立断言与数据完整性校验脚本，退出码 0）
2. **研究报告**：
   - `docs/onchain-research/nevm/N015_ALGORAND_CN.md`（<= 40 行简报）
3. **结构化产物**：
   - `ops/t2/nevm/N015/ALGORAND/RESULT.json`（结构化数字、scope、UNKNOWN、公式、SHA、端点）
   - `ops/t2/nevm/N015/ALGORAND/PROPOSED_ROW.json`（N003 拟新增行）
   - `ops/t2/nevm/N015/ALGORAND/DELIVERY_CN.md`（本交付说明）

## 3. 测试命令与实际输出
- **执行命令**：`python3 tools/onchain_research/n015_algorand_assert_test.py`
- **实际输出**：
```
=== Test 1: Raw Files & SHA256 Integrity ===
PASS: DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ.json.gz (raw_sha256=1c799a9550a3a4c1..., gz_sha256=a9a25cb38e1f3911...)
PASS: UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q.json.gz (raw_sha256=2a944f71f2cc87ec..., gz_sha256=fc5192338f87b6e7...)
PASS: ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA.json.gz (raw_sha256=90c0982b6b824e78..., gz_sha256=6a62eb3d3c345a09...)

=== Test 2: Independent Business Assertions on 3 Samples ===
PASS: Candidate 1 (Tinyman V2 Single Swap, 2,8114 microALGO payout to sender, not cyclic)
PASS: Candidate 2 (Deflex Router Hop 1, 8,884,846 USDC transferred, not cyclic)
PASS: Candidate 3 (Multi-hop Router Call, 6 inners, fee=14,000 microALGO, not cyclic)

=== Test 3: RESULT.json & PROPOSED_ROW.json Validation ===
PASS: RESULT.json and PROPOSED_ROW.json verified.

ALL 3 TESTS PASSED (EXIT CODE 0).
```

## 4. 浏览器复核链接与排除例
- **例 1**：`DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ`
  - Allo: https://allo.info/tx/DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ
  - Pera: https://explorer.perawallet.app/tx/DYGQB4QUE4B6X32SPRBISRI5AJMBPVFI6KELCYRCXA3KP7NF6MLQ
  - 判定：Tinyman V2 单笔兑换，非循环。
- **例 2**：`UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q`
  - Allo: https://allo.info/tx/UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q
  - Pera: https://explorer.perawallet.app/tx/UX4SRUD6BIJ43FYZ7DETV2PCOEYWMN3L33XZNPNOTWGH77TQZC4Q
  - 判定：Deflex Router 单向跨币兑换，非循环。
- **例 3**：`ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA`
  - Allo: https://allo.info/tx/ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA
  - Pera: https://explorer.perawallet.app/tx/ZIKZIHGGSMNTTI3G4YRNMYIQSZQNMP4TJIGVLIMKD2GIO34OJCYA
  - 判定：多应用组合跨币交互，非闭环循环。

## 5. 覆盖度与限制说明
- 抽样窗口 Round 65861640 至 65862940（1,301 round，3576 秒 / 59.60 分钟），包含 44,984 笔交易。
- 采用均匀步长 25 round 抽样（覆盖率 4.07%），并对 25 个 DEX 事务组进行了全量资产进出与 inner transaction 解构。
- 检出严格循环 n=0，样本退化（DEGENERATE）；建议保持低成本待命，待一级裁决。
