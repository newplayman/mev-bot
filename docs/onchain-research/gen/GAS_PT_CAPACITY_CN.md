# G-AS 冻结块 PT 小尺寸容量

- 范围：仅 Pendle/Morpho 两个冻结历史状态块：USDC 25829908、USDT 25829917；不代表全波或全周。
- 输入：`gaq_pt_route/out/repair-out/route_matrix.json` 与 `gaq2_historical_cash_quote/out/final-repair-out/`。
- 输入原始文件、request/response、官方 ABI/部署源码、route matrix 和新 stage 均由 manifest SHA 绑定；离线审计重建 request 参数、ID、response ID/body SHA 与结果。
- 每块已验证 PT decimals=6，1 PT 的精确块 StaticRouter smoke 成功；已有六个 25/50/100% 大额请求均为 execution revert 原始反例。
- 新采样每块最多 12 个唯一 size，使用已知成功与最小已知失败作整数二分；不重复旧 size。数值是本次观测到的成功/失败夹逼端点，区间内未采 size 及单调性均 UNKNOWN。
- 本 stage 共 24 个新 size 查询与 2 个 `previewRedeem` 请求，预扣 676 CU；在 G-A 共享 journal 内 flock/fsync，未超过新 stage 或 GAQ 系列上限。
- 实测成功下界：USDC `105211178` raw PT；USDT `152051959` raw PT。本次最小已观测失败尺寸分别为 `157316767` 与 `189814949` raw PT；观测端点间距分别为 52,105,589 和 37,762,990 raw；真正容量边界及单调性仍 UNKNOWN。
- 成功尺寸对应的实际 SY `previewRedeem(reUSD, amount)` view 均已请求并成功；输出等于输入 raw 数量。该预览不是借款币现金报价。
- 依据已验 Morpho accrued 状态、shares→assets 向上舍入、seizure 向下舍入和抵押余额，反算的 partial repaidShares 见 `capacity.json`；仅是数学容量见证，不证明实际捕获或赢家。
- reUSD→USDC/USDT 路径、精确块 DEX 池与流动性、现金腿、净利、infra 成本与 G015 均 UNKNOWN；没有把 gross 叫 net，也未假设 peg 或免费 infra。
- 未覆盖其它块、全波、全周、真实成交或清算因果；完整目标未完成。没有命名未获源码证明的 revert selector。
- 输出与原 request/response raw 位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gas_pt_capacity/`；`manifest.json` 绑定代码 SHA、输入 SHA、输出 SHA 和 raw pointer。
- 离线复核：`python3 tools/onchain_research/gen_gas_pt_capacity.py --offline-audit`。
- 回归：`python3 -m unittest tests/test_gen_gas_pt_capacity.py -v`；包含旧大额真实 raw revert 反例。

二级首轮有界部分验收 T195：3tests/26原request-responseSHA-ID-params-预扣/两父SY预览/两partialShares整数见证通过。只接受观测成功与失败端点及对应预览；排除原capacity.json字段upper_bound_exclusive_for_success所暗示的连续成功区间/全域上限，未证单调性不得使用该字段推断。对应partialShares的实际seizure可能不同于已查PT数量，不能把数学见证当已模拟的完整清算现金链。现金腿/净USD/G015仍UNKNOWN。通用collector失败时原body落盘路径未完整验收，本次26已落盘请求诊断可核；原raw不改、不追加重复采集。
