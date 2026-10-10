# N015 VAULTA 任务交付说明

## 1. Git 状态与提交分支
- **分支**：
- **提交 Commit**：`nevm/n015-vaulta`
- **工作目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-vaulta`
- **数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/VAULTA/20261010T221356Z-quota-resume-high`（容量 264KB，严格 <= 2GB 外置盘）

## 2. 交付产物路径清单
1. **测试与普查工具**：
   - `tools/onchain_research/n015_vaulta_census.py`（端点探测、1小时冻结窗口区块均匀采样、DEX循环与去重解析、结构化导出）
   - `tools/onchain_research/n015_vaulta_assert_test.py`（原始数据SHA校验、3笔循环与2笔排除独立业务断言、退出码 0）
2. **研究报告**：
   - `docs/onchain-research/nevm/N015_VAULTA_CN.md`（<= 40 行，实际 17 行精炼简报）
3. **结构化产物**：
   - `ops/t2/nevm/N015/VAULTA/RESULT.json`（结构化数字、scope、UNKNOWN、公式、SHA、端点）
   - `ops/t2/nevm/N015/VAULTA/PROPOSED_ROW.json`（N003 拟新增行）
   - `ops/t2/nevm/N015/VAULTA/DELIVERY_CN.md`（本交付说明）

## 3. 测试命令与实际输出
- **执行命令**：`python3 tools/onchain_research/n015_vaulta_assert_test.py`
- **实际输出**：
```
=== Test 1: Raw Files & SHA256 Integrity ===
PASS: Verified 57 gzip raw files with zero SHA256 delta.

=== Test 2: Independent Business Assertions on 3 Samples + 2 Excluded ===
PASS: Sample 1 (Defibox + Alcor, A gross out 0.1302, in 0.1307, net +0.0005 A, 3 DEX swaps)
PASS: Sample 2 (Alcor 4-Pool, A gross out 0.0400, in 0.0403, net +0.0003 A, 4 DEX swaps)
PASS: Sample 3 (Defibox + Alcor, EOS gross out 0.0400, in 0.0402, net +0.0002 EOS, 4 DEX swaps)
PASS: Excluded 1 (PowerUp Resource delegation, non-cyclical, rejected: 资产 eosio.token::EOS 净收益非正: 支出 5.0, 收回 5.0, 差值 0.000000)
PASS: Excluded 2 (Single-way A -> EOS swap, rejected: 无同一资产闭环出入（未同时存在支出与收回）)

=== Test 3: RESULT.json & PROPOSED_ROW.json Validation ===
PASS: Schema, Degeneracy rules, and PROPOSED_ROW.json successfully validated.

ALL 3 TEST SUITES PASSED (EXIT CODE 0).
```

## 4. 浏览器复核链接与排除例
- **样本 1（严格循环）**：`8554c0838f317fe035d399e760481c98aa511d2ee0ecaee5bcfad8acafc6618b`
  - EOSAuthority: https://eosauthority.com/transaction/8554c0838f317fe035d399e760481c98aa511d2ee0ecaee5bcfad8acafc6618b
  - Bloks: https://bloks.io/transaction/8554c0838f317fe035d399e760481c98aa511d2ee0ecaee5bcfad8acafc6618b
  - 发起者：`swapdogedoge`，资产：`core.vaulta::A`
  - 判定：Defibox（pair 2574）+ Alcor（pool 634 & 631），支出 0.1302 A，收回 0.1307 A，净差额 +0.0005 A，中间资产 V 净变动 0.0，严格循环成立。
- **样本 2（严格循环）**：`dc404a55543fbe5f4f2644e1f8a16c3550dffea9e342ce1500fbacaeed7fe610`
  - EOSAuthority: https://eosauthority.com/transaction/dc404a55543fbe5f4f2644e1f8a16c3550dffea9e342ce1500fbacaeed7fe610
  - Bloks: https://bloks.io/transaction/dc404a55543fbe5f4f2644e1f8a16c3550dffea9e342ce1500fbacaeed7fe610
  - 发起者：`swapdogedoge`，资产：`core.vaulta::A`
  - 判定：Alcor 4 池循环（pool 633, 704, 667, 669），支出 0.0400 A，收回 0.0403 A，净差额 +0.0003 A，中间资产 HU 尘埃 0.000089 HU，严格循环成立。
- **样本 3（严格循环）**：`4607be4878dd3f5da2c1850a930ecb1bdff32b7faf9f64d9a962af086404c13d`
  - EOSAuthority: https://eosauthority.com/transaction/4607be4878dd3f5da2c1850a930ecb1bdff32b7faf9f64d9a962af086404c13d
  - Bloks: https://bloks.io/transaction/4607be4878dd3f5da2c1850a930ecb1bdff32b7faf9f64d9a962af086404c13d
  - 发起者：`swapdogedoge`，资产：`eosio.token::EOS`
  - 判定：Defibox（pair 28）+ Alcor（pool 690, 700, 162），支出 0.0400 EOS，收回 0.0402 EOS，净差额 +0.0002 EOS，中间资产 CHEX 尘埃 0.000158 CHEX，严格循环成立。
- **排除例 1（非套利资源代理）**：`656eaa40c298a6a21611f52fd9b1988ec3bd098f28a1200940ce072184346851`
  - 判定：`core.vaulta::powerup` 协议代付购买 CPU/NET，出入 5.0000 EOS 净利为 0（差值 0.000000），非 DEX 流动性池套利。
- **排除例 2（单向换汇）**：`bf9d13ebeb7e8e3fb3a582b5c5ea78b40f2ce339257d422d2df2c5b039cea1eb`
  - 判定：支出 0.0005 A，收回 0.0015 EOS，无闭环收回，排除。

## 5. 覆盖度与限制说明
- 冻结窗口 Block 524717800 至 524725000（7,201 区块，3600.5 秒 / 1.00 小时）。
- 步长 144 均匀抽样 51 个区块（覆盖率 0.71%），记录 523 笔交易，CPU 消耗 110,683 us，NET 消耗 7,652 words。
- 公共免鉴权端点（Greymass / EOSAmsterdam）费用为 $0.00/月，导致纯数学除法覆盖比分母为 0，显式标 `DEGENERATE`（无法折算）。
- 检出真实严格循环 n=3，但单笔净利极小（+0.0002 EOS 至 +0.0005 A），代币 A 缺少权威 CEX 外部定价源，宏观日化上界保持 UNKNOWN。建议低成本待命，待一级裁决。
