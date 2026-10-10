# N015-TEZOS 普查交付报告 (高证据修复版)

## 1. 任务概况与执行环境
- **网络**: Tezos 主网 (Michelson 虚拟机，FA1.2 / FA2 代币标准，原生 XTZ)
- **分支**: `nevm/n015-tezos`
- **工作目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-tezos`
- **原冻结缓存 (只读)**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TEZOS/20261010T215007Z`
- **输出高证据缓存**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TEZOS/20261010T215007Z-high`
- **公共端点**:
  - TzKT REST API: `https://api.tzkt.io/v1` (免鉴权，<= 5 rps，带退避)
  - TzKT RPC: `https://rpc.tzkt.io/mainnet/chains/main/blocks/head/header`

## 2. 针对 v2 审查失败项的逐项根本性修复
针对用户提供的 v2 审查失败证据，本轮完成了第一性原理的严格离线重构：
1. **中途资产残余阈值错误 (修复 threshold 1e9)**:
   - 原代码使用宽松的 `1000000000` 阈值，导致中间资产巨额亏损 (如 140 XTZ 或 999999999 代币亏损) 被错误放行。
   - **修复**: 在 `n015_tezos_strict_gate.py` 中实施严格判定：所有非 A 资产的净差额必须严格满足 `abs(inflow - outflow) <= 1` raw dust 限制。
2. **状态门控失效 (修复 status variable not used)**:
   - 原代码提取了 `status` 却未加入最终判定。
   - **修复**: 遍历 operation group 内全部外部及内部 operation，严格要求每个 operation 的 `status == "applied"`。若有任何 `failed`、`backtracked` 或 `skipped`，全组一律拒绝。
3. **代币身份合并错误 (修复 token symbol used as identity)**:
   - 原代码使用 symbol 作为键，导致同名不同合约代币被误混淆合并。
   - **修复**: 全面采用完整身份元组 `f"{contract}:{tokenId}"`，原生 XTZ 采用专用唯一标识 `__tezos_native_xtz__:0`。
4. **范围关联越界漏洞 (修复 transfer transactionId min/max range)**:
   - 原代码使用 `id_min <= txid <= id_max`，导致并发其他 group 的转账被错误混入。
   - **修复**: 改为精确哈希集合成员测试 `txid in group_op_ids`。
5. **DEX 计数缺乏执行与去重证明**:
   - 原代码仅凭 entrypoint / alias 字符串包含关系计数。
   - **修复**: 针对池合约地址去重，验证实际代币/XTZ 转移，将 SpicySwap 等多步回调合并为 1 笔实际池 swap，要求去重后独立 pool swaps $\ge 2$。
6. **未验证稳定币平价与旧结论驳回**:
   - 原代码硬编码稳定币 $1.00 USD，无窗口平价凭证。
   - **修复**: 官方窗口 quote (TzKT level 15317376) 仅有 XTZ_USD = 0.298815，无 FA1.2/FA2 稳定币官方报价。严格按照规范将稳定币 USD 净额及日化外推标记为 `UNKNOWN`。
   - **旧结论明确驳回**: 原声称的 14 笔、92.86% 份额及 $0.048/天已被正式标记为 `REJECTED/UNKNOWN`。经严格门控重算，窗口内证实为 **12 笔** 严格套利，全部由单一签名者 `tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK` 垄断 (100.0%)。

## 3. 合成测试与独立样本验证套件

运行测试命令：
```bash
python3 tools/onchain_research/n015_tezos_synthetic_test.py
```

实际运行输出：
```text
============================================================
Running N015 Tezos Strict Gate Synthetic & Independent Verification Tests
============================================================
PASS: [1/7] Synthetic Positive (3-hop loop, gross profit +5000, dust 0, status applied)
PASS: [2/7] Synthetic Negative 1 (User Counterexample rejected due to failed status)
PASS: [3/7] Synthetic Negative 2 (Dust 1e9 / B-loss 999999999 rejected by strict dust <= 1 bound)
PASS: [4/7] Synthetic Negative 3 (Symbol collision rejected; exact (contract, tokenId) enforced)
PASS: [5/7] Synthetic Negative 4 (Single DEX swap rejected; >= 2 DEX swaps enforced)
PASS: [6/7] Synthetic Negative 5 (Cross-group transfer 6002 strictly excluded by exact op ID matching)
PASS: [7/7] Mainnet 3 Verified Raw Samples (SHA256, op IDs, exact profit +4659, +3102, +2392 confirmed)
============================================================
ALL 7 SYNTHETIC & INDEPENDENT VERIFICATION TESTS PASSED SUCCESSFULLY!
============================================================
```

## 4. 全量普查分析运行

运行命令：
```bash
python3 tools/onchain_research/n015_tezos_analyze.py
```

实际运行输出：
```text
Execution completed.
Total screened: 51
Strict proven count: 12
Top1 Share: 100.0% (tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK (Johnny Sins))
Candidates output count: 3
  Candidate 1: ooCRQxACqJqzveDe1DhdiR9fY8fF1bSxXeoqK1fyxDrPudf6MRQ gross_raw=4659 hops=3 sha=534c9e86bb3b485d...
  Candidate 2: onfPpRxWyvjmsdoMhPapBS3SgLcCpFEYTiSZLpD7SAWFkvdXgF9 gross_raw=3102 hops=4 sha=c22e47dfdfa1c41e...
  Candidate 3: oowG5zkLSYszW5uFL1AKjdYvpwXxdgfSNkCaGauaTbsfwvpAQDW gross_raw=2392 hops=4 sha=d72fb42173307390...
```

## 5. 三笔已核实真实例 (Raw Precision Evidence)
1. **Hash: `ooCRQxACqJqzveDe1DhdiR9fY8fF1bSxXeoqK1fyxDrPudf6MRQ`** (3 跳)
   - 浏览器: [https://tzkt.io/ooCRQxACqJqzveDe1DhdiR9fY8fF1bSxXeoqK1fyxDrPudf6MRQ](https://tzkt.io/ooCRQxACqJqzveDe1DhdiR9fY8fF1bSxXeoqK1fyxDrPudf6MRQ)
   - 原始响应 SHA256: `534c9e86bb3b485d65c8e82885f31fcf623e2b2b74eef4a86c868fbd9906fa88`
   - 签名者: `tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK`
   - 路由: QuipuSwap kUSD/USDt -> Plenty kUSD/USDC.e -> Plenty USDt/USDC.e
   - 资产流: USDt 出 1,696,305 raw -> 进 1,700,964 raw (毛利: +4,659 raw，6位小数)
   - 成本: Gas 48,794, BakerFee 10,109 mutez (折合 $0.003021 USD，XTZ=$0.298815)
   - USD 净利: `UNKNOWN` (无官方窗口平价凭证)

2. **Hash: `onfPpRxWyvjmsdoMhPapBS3SgLcCpFEYTiSZLpD7SAWFkvdXgF9`** (4 跳)
   - 浏览器: [https://tzkt.io/onfPpRxWyvjmsdoMhPapBS3SgLcCpFEYTiSZLpD7SAWFkvdXgF9](https://tzkt.io/onfPpRxWyvjmsdoMhPapBS3SgLcCpFEYTiSZLpD7SAWFkvdXgF9)
   - 原始响应 SHA256: `c22e47dfdfa1c41e5916d6317cd9d79856f6205d388e59e90d1cdfbe26988e2b`
   - 签名者: `tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK`
   - 路由: FlatYouves -> Alien's Exchange -> Plenty kUSD/USDC.e -> Plenty USDt/USDC.e
   - 资产流: USDt 出 778,593 raw -> 进 781,695 raw (毛利: +3,102 raw，6位小数)
   - 成本: Gas 60,248, BakerFee 9,308 mutez (折合 $0.002781 USD)
   - USD 净利: `UNKNOWN` (无官方窗口平价凭证)

3. **Hash: `oowG5zkLSYszW5uFL1AKjdYvpwXxdgfSNkCaGauaTbsfwvpAQDW`** (4 跳)
   - 浏览器: [https://tzkt.io/oowG5zkLSYszW5uFL1AKjdYvpwXxdgfSNkCaGauaTbsfwvpAQDW](https://tzkt.io/oowG5zkLSYszW5uFL1AKjdYvpwXxdgfSNkCaGauaTbsfwvpAQDW)
   - 原始响应 SHA256: `d72fb42173307390db1d1cf3605d68ce297883e9b381f5161180b102855775ca`
   - 签名者: `tz1dgVeTDwo5G9w9Ky6AUJGurTvDb1NNE5UK`
   - 路由: Plenty kUSD/USDt -> Plenty kUSD/USDC.e -> Plenty USDtz/USDC.e -> Plenty USDtz/USDT
   - 资产流: USDt 出 472,685 raw -> 进 475,077 raw (毛利: +2,392 raw，6位小数)
   - 成本: Gas 59,385, BakerFee 7,862 mutez (折合 $0.002349 USD)
   - USD 净利: `UNKNOWN` (无官方窗口平价凭证)

## 6. 裁决建议与设施成本
- **最终裁决建议**: **待一级裁决**
- **核心论据**:
  1. Tezos 上存在可履行的 3/4 跳原子循环套利生态，但单笔毛利极微薄 (USDt 仅数千 raw 单位)；
  2. 市场呈现单机高度垄断 (单一签名者占 100% 份额)；
  3. 公共免鉴权端点不可作为高频套利基础设施，私有 baker 直连、节点维护与资金沉淀成本显著高于当前微薄收益，因此建议待一级裁决。
