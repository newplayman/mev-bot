# T013a: 基于实时固定区块哈希状态 (Fresh-Hash-State) 的有限几何界限模型测算报告

---

## 1. 核心假设与科学边界说明

1. **全新独立实时哈希几何假设 (New Fresh-Hash-State Finite Geometry Hypothesis)**：
   - 本研究建立在当前实时区块头哈希锁定（pinned blockhash EIP-1898）下的物理状态之上。
   - **区别声明**：本项目不是 T008 的历史流动性 $L$ 回测，也不是 T006 的因果时序重试，而是直接消费由单批次多字段一致性探针（T010）认证的最新区块状态（N=82764120，Hash=`0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38`）。
2. **纯整数与保守无跨界约束 (Conservative Non-Crossing Bound)**：
   - 采用纯整数位移与精确分数算术（对标 Uniswap V3 生产级数学内核），绝不引入浮点舍入误差。
   - 在缺少全量 tick bitmap 证据的前提下，强制执行**保守无跨界边界限制**：双腿兑换严格限制在各自当前 tick spacing 边界区间内，绝不跨越最近已初始化边界，杜绝流动性跳变假设。
3. **严格事实为本与零粉饰原则**：
   - 脚本中**严禁预先写死任何结论性句子**，所有结论完全由测算判据变量动态拼接，随数据输入完全可逆。
   - **明确声明：结论为负（未测得理论正收益，净收益差值 $\le 0$）是完全可接受、甚至符合 AMM 定价物理现实的客观测量事实，绝不粉饰**。
4. **拒绝形容词替代计算**：
   - 所有分析必须紧跟精确数值与差值；
   - 经济参数（Gas 消耗、代币税费 tax、未来优先费竞价 future qb priority、资金占用成本 capital 与执行延迟滑点 execution）未知，统一明确注明：`ourEV = UNKNOWN`，`USD EV = null`，做不出换算显式注明「无法折算，原因是 gas/tax/futureqbpriority/capital/execution unknown」。
   - 严禁在此主张任何跨区块持久机会（`no persistent opportunity claim`）。
5. **退化判据隔离**：
   - 若分母为 0、有效阶梯样本量 $n < 5$ 或代币对不匹配，显式标记 `DEGENERATE` 并排除出总判决。

---

## 2. 真实链上输入消费与强校验结果 (Input Verification)

- **输入数据源**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_coherent_actual.json`
- **基准区块高度**：$N = 82764120$
- **基准区块哈希**：`0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38`
- **复测区块哈希**：`0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38`
- **哈希一致性状态**：`hash_matched = True`，前后哈希差值 $= 0$
- **上游一致性裁决**：`COHERENT_VERIFIED`（单批次 12 项 EIP-1898 状态调用 100% 成功解码自洽）

### 评估池强校验明细

| 属性项 | Pool 0 (`0x52e6...71ca`) | Pool 1 (`0x69bf...8d9a`) | 跨池一致性与规范比对 |
|---|---|---|---|
| **Token 0** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 两池地址完全一致，差值 $= 0$ |
| **Token 1** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 两池地址完全一致，差值 $= 0$ |
| **代币顺序** | `token0 < token1` (合规) | `token0 < token1` (合规) | 两池同序，校验通过 |
| **当前实时 L** | $3,815,748,665,665,428,955$ ($>0$) | $933,802,778,830,723,698$ ($>0$) | 实时锁定状态，非历史旧值 |
| **费率 (fee)** | $100$ ($0.01\%$) | $500$ ($0.05\%$) | 均满足 $0 \le fee < 1,000,000$ |
| **Tick Spacing** | $1$ | $10$ | 均满足 $ts > 0$ |
| **当前 Tick** | $-197,808$ | $-197,809$ | 均处于有效区间 $[-887272, 887272]$ |
| **当前 sqrtPriceX96** | $4,015,738,012,403,550,437,304,207$ | $4,015,403,728,988,216,762,476,676$ | 均处于各自当前 tick 边界内 |

---

## 3. 有限几何非跨界阶梯测算数据 (Finite Bounds Ladder)

针对代币两方向（Token0-start 与 Token1-start），在不跨越各自当前 tick spacing 边界（Pool0 区间 $[-197808, -197807]$，Pool1 区间 $[-197810, -197800]$）的前提下，测试 8 档输入上限百分比：

- **有效阶梯测算样本数**：$26$（$> 5$，无样本量退化，`is_degenerate = False`）
- **测得理论正利润样本数**：$0$
- **非正利润样本数**：$26$
- **最佳理论本币净收益差值**：$0$ 原生单位（无套利空间）
- **测算明细抽样（Token 0 起始，Pool 0 -> Pool 1）**：
  - 阶梯 $1\%$：输入 $29,781,837,518,851,185$，产出 $29,768,865,603,624,836$，理论净收益差值 $= -12,971,915,226,349$ 原生单位；
  - 阶梯 $5\%$：输入 $148,909,187,594,255,929$，产出 $148,843,132,107,689,115$，理论净收益差值 $= -66,055,486,566,814$ 原生单位；
  - 阶梯 $10\%$：输入 $297,818,375,188,511,858$，产出 $297,683,270,792,900,635$，理论净收益差值 $= -135,104,395,611,223$ 原生单位；
  - 阶梯 $50\%$：输入 $1,489,091,875,942,559,291$，产出 $1,488,296,623,978,574,182$，理论净收益差值 $= -795,251,963,985,109$ 原生单位。

### 动态装配判定结论
```text
测量基准锁定于区块 N=82764120（哈希=0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38），哈希匹配认证状态=True。 分析池对：Pool0=0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca（L=3815748665665428955，fee=100，ts=1）与 Pool1=0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a（L=933802778830723698，fee=500，ts=10）。 代币对同序一致认证：token0=0x0bd7d308f8e1639fab988df18a8011f41eacad73，token1=0x5fc5360d0400a0fd4f2af552add042d716f1d168，池间代币一致差值=0。 当前两池有限几何边界在不跨界约束下测试完成：有效阶梯测算样本数=26，其中正利润样本数=0，非正利润样本数=26。 在当前固定哈希状态与费率约束下，不跨界边界内未测得任何正向套利利润（最佳净收益差值=0 原生单位）。结论为负是完全可接受的客观测量事实，不予粉饰。 经济边界声明：由于真实 Gas 消耗、潜在转账税费/代币税 (tax)、未来优先费竞价 (future qb priority)、资金占用成本 (capital) 与执行延迟滑点 (execution) 均未知，我们的 EV 裁决统一标记为 UNKNOWN，折合 USD 估值标记为 null（无法折算，原因是 gas/tax/futureqbpriority/capital/execution unknown）。严禁在此主张任何跨区块持久套利机会（no persistent opportunity claim）。
```

---

## 4. 离线仿真测试套件 (Offline Unit Tests)

测试命令：`python3 -m unittest test_t013_live_bounds.py -v`

测试结果覆盖 9 个核心分支场景：
1. `test_crossed_boundary_protection`: 边界截断保护生效，超过边界的输入在边界价格处截断，绝不跨越。
2. `test_zero_liquidity_declines_verification`: 某池 $L=0$ 时强校验拒绝，判定 `UNKNOWN_VERIFICATION_DECLINED`。
3. `test_zero_fee_is_allowed`: 验证费率允许为 $0$。
4. `test_reversed_token_pair_declines_verification`: 代币对反向或不匹配时拒绝认证。
5. `test_hash_unverified_declines_verification`: 区块哈希前后不匹配时拒绝认证。
6. `test_missing_input_file_returns_pendingunknown`: 输入文件缺失时返回 `PENDINGUNKNOWN_INPUT_MISSING`，且 `nofileexistsEV`。
7. `test_l_positive_but_no_ev_conservative_claim`: $L>0$ 但理论收益为负时，正确判定，`ourEV = UNKNOWN`，`USD EV = null`。
8. `test_hypothetical_positive_ladder`: 理论正价差场景，阶梯测算得出理论正收益，但由于未包含外部经济参数，`ourEV` 依然严格标为 `UNKNOWN`。
9. `test_degenerate_detection_when_ladder_sample_too_small`: 当几何区间无法支持足够阶梯（$n < 5$）时，显式标记 `DEGENERATE` 并隔离。

所有测试保留临时 fixtures（位于外部 `$TMPDIR` 下），无任何文件删除调用。

---

## 5. 产出产物与交付状态声明

- **外部 JSON 交付产物**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T013a_live_bounds.json`
- **允许代码与测试文件**：
  - `tools/chain_census/t013_live_bounds.py`
  - `test_t013_live_bounds.py`
  - `ops/tri3/T013a_LIVE_BOUNDS_CN.md`
- **STOPwrites**：代码与文档编写完毕，准备原子提交后终止所有写操作。
