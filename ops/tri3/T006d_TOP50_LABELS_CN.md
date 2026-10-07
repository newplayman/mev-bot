> 主代理终检：50笔严格样本actualreceipts全部status1/block/index/hash匹配。全样本各笔机制保持UNKNOWN，不叫路线判负；UNKNOWN sample50是实际人工可复核表。源码/创建时间/LST真实汇率证据缺失不按0收益算。17tests通过。详artifacts REPORT-T006d。

# T006d TOP 50 样本严格审计与机制分类实证报告

## 1. 审计概述与数据源 Provenance

- **Basis 输入文件 SHA-256**: `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1`
- **Evidence 证据文件**: 未提供（无外部回执/事件证据，机制分类进入严格客观 UNKNOWN 基线）
- **全样本去重交易总数**: 12403 笔
- **全样本有限净利交易数**: 12254 笔
- **全样本净利缺失交易数**: 149 笔（显式隔离，禁止粗暴归零）
- **全样本重复交易哈希数**: 0 笔（已严格去重）
- **全样本已知净利总和**: $2081.6022
- **采样窗口时长**: 14399.93 秒 (4.0000 小时)
- **全样本已知净利捕获速率**: $520.4030 / 小时

---

## 2. TOP 50 样本分布与集中度测算

- **TOP 50 净利总额**: $901.8165
- **TOP 50 净利范围**: [$5.5647 .. $131.7055]
- **TOP 5 集中度 (CR5)**: 16.32% ($339.80)
- **TOP 10 集中度 (CR10)**: 23.52% ($489.62)
- **TOP 50 集中度 (CR50)**: 43.32% ($901.82)
- **TOP 50 与 TOP 10 集中度差值**: 19.80% ($412.20)
- **样本赫芬达尔-赫希曼指数 (HHI)**: 466.29

---

## 3. 互斥机制分类与守恒性校验 (Conservation)

机制分类遵循严格互斥与能量守恒定律，总笔数必须严格等于 50，总金额必须严格等于 TOP 50 净利总和：

| 机制分类 (Mechanism) | 样本笔数 (Count) | 笔数占比 (%) | 净利总额 ($) | 净利占比 (%) | 证据判定基准 |
|---|---|---|---|---|---|
| `LIQUIDATION` | 0 | 0.00% | $0.0000 | 0.00% | 回执成功 + LiquidationCall事件 + 协议身份 |
| `NEW_POOL` | 0 | 0.00% | $0.0000 | 0.00% | 回执成功 + creation_block < arb_block + 同池显式年龄 |
| `LST_RATE_ARB` | 0 | 0.00% | $0.0000 | 0.00% | 回执成功 + 资产单位换算/汇率偏离证明 |
| `STRUCTURAL_DEX_ARB` | 0 | 0.00% | $0.0000 | 0.00% | 回执成功 + 纯DEX周期路径证实 |
| `UNKNOWN` | 50 | 100.00% | $901.8165 | 100.00% | 缺乏外部证据或证据矛盾，客观归入未证实 |
| **合计 (Total)** | **50** | **100.00%** | **$901.8165** | **100.00%** | **守恒校验: 通过 (Conserved)** |

---

## 4. 独立结构路由维度统计 (Structural Route Overlaps)

各拓扑维度为链上客观观测事实，存在互相重叠，绝不作为机制利润证明：

| 拓扑结构维度 (Structural Route) | 交易笔数 (Count) | 笔数占比 (%) | 对应净利 ($) | 净利占比 (%) | 拓扑定义与判定逻辑 |
|---|---|---|---|---|---|
| `2-leg` | 14 | 28.00% | $211.7750 | 23.48% | 正好包含 2 段 swap 交易腿 |
| `3-leg` | 35 | 70.00% | $681.4782 | 75.57% | 正好包含 3 段 swap 交易腿 |
| `4-leg+` | 1 | 2.00% | $8.5632 | 0.95% | 包含 4 段或以上 swap 交易腿 |
| `touches_hooked` | 24 | 48.00% | $603.4112 | 66.91% | 涉及 Uniswap v4 Hook 合约 |
| `crossfee` | 15 | 30.00% | $220.3383 | 24.43% | 同一交易涉及完全相同代币对但费率/协议不同的池 |
| `outside_wl` | 14 | 28.00% | $368.5045 | 40.86% | 包含至少 1 个不在白名单的观察池或代币 |

---

## 5. TOP 50 逐笔明细核查表 (Manual Review Table)

| # | 交易哈希 (Tx Hash) | 区块 | Swaps | 毛利 ($) | Gas ($) | 净利 ($) | Hook | 白名单外 | 同币跨费 | 机制分类 | 强度 | 证据/未知原因 | qb+1 状态 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `0xd1621382...263fe7` | 82236979 | 3 | $131.7208 | $0.0153 | $131.7055 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 2 | `0x93d4ac74...0a9a6` | 82194685 | 2 | $58.3522 | $0.0141 | $58.3381 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 3 | `0x89514bee...bd4872` | 82281861 | 3 | $57.8259 | $0.0173 | $57.8085 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 4 | `0xf4355148...ee0917` | 82276532 | 3 | $54.5824 | $0.0162 | $54.5662 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 5 | `0xef1962c5...0d4f04` | 82187640 | 3 | $37.4069 | $0.0229 | $37.3840 | N | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 6 | `0xfd576a0d...da721c` | 82101683 | 3 | $32.4172 | $0.0161 | $32.4011 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 7 | `0xed20e8b1...5bf777` | 81822557 | 3 | $31.8340 | $0.0162 | $31.8178 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 8 | `0xa6455bb3...90db86` | 82103554 | 3 | $30.8879 | $0.0195 | $30.8684 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 9 | `0xbfa08f16...e37cfc` | 81813470 | 3 | $27.9157 | $0.0192 | $27.8965 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 10 | `0x0eb34b52...c8d5d1` | 82173151 | 3 | $26.8523 | $0.0207 | $26.8316 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 11 | `0xecbce607...a9ff1a` | 82062608 | 3 | $25.2635 | $0.0175 | $25.2460 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 12 | `0xd0e8c459...61dfbd` | 82071987 | 3 | $24.7770 | $0.0198 | $24.7572 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 13 | `0x40bcbeaa...ff9550` | 82138760 | 3 | $21.9442 | $0.0175 | $21.9267 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 14 | `0x60010852...6ff535` | 82173551 | 3 | $18.4239 | $0.0210 | $18.4029 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 15 | `0x915bca7e...5c5f49` | 82236306 | 3 | $17.6536 | $0.0191 | $17.6345 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 16 | `0xa102871b...062402` | 82216524 | 3 | $17.3942 | $0.0223 | $17.3718 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 17 | `0x718a280c...ca0ca5` | 81822396 | 3 | $16.9453 | $0.0169 | $16.9284 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 18 | `0xfa3d1796...e6f540` | 82329244 | 2 | $16.4886 | $0.0253 | $16.4633 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 19 | `0x98f8fc6c...a6bbf0` | 82155799 | 2 | $16.2974 | $0.0229 | $16.2745 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 20 | `0x51c720ff...8a65bb` | 82064115 | 3 | $16.0370 | $0.0205 | $16.0165 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 21 | `0x6a053cbb...9aeaf2` | 81710927 | 2 | $15.5458 | $0.0142 | $15.5316 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 22 | `0x32cf05d3...2d14cb` | 82182054 | 2 | $14.6543 | $0.0177 | $14.6366 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 23 | `0x948ce664...156bb2` | 81861962 | 2 | $12.3397 | $0.0208 | $12.3188 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 24 | `0x9a8435d0...ec366c` | 81966551 | 2 | $11.7583 | $0.0195 | $11.7388 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 25 | `0x9b4b08aa...ad8059` | 81816738 | 3 | $11.1396 | $0.0171 | $11.1225 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 26 | `0x5824c084...dfb90c` | 81977931 | 2 | $10.9702 | $0.0135 | $10.9567 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 27 | `0xbf38f801...9ea7a8` | 81976133 | 3 | $9.9091 | $0.0114 | $9.8977 | N | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 28 | `0x942e9733...6615f9` | 81811614 | 3 | $9.6819 | $0.0134 | $9.6685 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 29 | `0x63581e8c...a9e0e5` | 82396743 | 2 | $9.2838 | $0.0173 | $9.2665 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 30 | `0x57afc94c...247654` | 82209413 | 3 | $9.2766 | $0.0106 | $9.2659 | N | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 31 | `0x9abcc995...bf1281` | 82343771 | 3 | $9.0130 | $0.0197 | $8.9934 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 32 | `0x2bdd6960...cb9434` | 81820905 | 3 | $8.7251 | $0.0168 | $8.7082 | N | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 33 | `0x6726d890...5af534` | 82178331 | 4 | $8.6000 | $0.0367 | $8.5632 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 34 | `0x55445f95...558caf` | 81775290 | 3 | $8.2536 | $0.0245 | $8.2291 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 35 | `0xc3e012eb...f36896` | 82249002 | 3 | $7.9897 | $0.0230 | $7.9667 | N | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 36 | `0xb5d42be5...eb2c9e` | 82142995 | 3 | $7.9413 | $0.0226 | $7.9187 | N | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 37 | `0x06aba363...53b83d` | 82107057 | 2 | $7.9213 | $0.0543 | $7.8670 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 38 | `0x186cc0fa...a8c3cc` | 82081247 | 3 | $7.8213 | $0.0199 | $7.8014 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 39 | `0xa4149574...5b6474` | 82133470 | 3 | $7.5196 | $0.0178 | $7.5018 | N | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 40 | `0xe913b5bc...d5fb4a` | 82233711 | 2 | $7.4346 | $0.0224 | $7.4122 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 41 | `0xe1beb056...0501e8` | 81819320 | 3 | $7.2187 | $0.0123 | $7.2064 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 42 | `0xb4d829c2...0d1fc2` | 82318588 | 3 | $7.1037 | $0.0207 | $7.0829 | N | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 43 | `0x0a1a2d41...b07be6` | 81814327 | 3 | $7.0398 | $0.0142 | $7.0256 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 44 | `0x27615001...072f4a` | 82349811 | 3 | $6.9997 | $0.0156 | $6.9841 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 45 | `0xbb41b307...e6f48f` | 82375384 | 3 | $6.7869 | $0.0139 | $6.7730 | N | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 46 | `0xda709ef9...ec7e41` | 82394905 | 3 | $6.5547 | $0.0206 | $6.5341 | N | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 47 | `0xfe6d151e...05c0af` | 82065732 | 3 | $6.2475 | $0.0242 | $6.2233 | Y | Y | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 48 | `0xa58e28a2...c027d7` | 81979137 | 2 | $6.0601 | $0.0099 | $6.0502 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 49 | `0x0fc098a0...f1dadc` | 81943933 | 2 | $5.6091 | $0.0289 | $5.5802 | N | N | Y | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |
| 50 | `0xddcf80f3...24d59b` | 82188122 | 3 | $5.5861 | $0.0215 | $5.5647 | Y | N | N | `UNKNOWN` | UNVERIFIED | `NO_EVIDENCE_SUPPLIED` | `UNKNOWN_NO_SAMEBLOCK_BID_PROOF` |

---

## 6. 实证结论与动态裁决 (Assembled Dynamic Verdicts)

1. 在全样本 12403 笔去重交易（其中有效有限净利交易 12254 笔，净利缺失交易 149 笔）中，TOP 50 净利总和为 $901.82，占全样本已知净利总和 $2081.60 的 43.32%。前 10 笔净利占比为 23.52%（$489.62），TOP 50 与 TOP 10 集中度差值为 19.80%（$412.20），样本 HHI 指数为 466.29。
2. 依据严格证据标准（清算须回执成功+已验证事件+协议身份；新池须池创建在前+同池显式年龄+实际路径；LST须汇率换算证明）：已知确证机制交易为 0 笔（占比 0.00%，金额 $0.00）；未获实证/未知机制交易为 50 笔（占比 100.00%，金额 $901.82）。依据第一性原理，在缺乏独立有效证据时判定为负（50/50 笔未获证实）是客观且预期的科学实证结果，严禁主观粉饰或假阳性推断。
3. 独立观测的结构化路由属性展现明显多维重叠：其中 2-leg 交易 14 笔（$211.78），3-leg 交易 35 笔（$681.48），4-leg+ 交易 1 笔（$8.56），涉及 Hook 交易 24 笔（$603.41），同币跨费率/跨池 (CrossFee) 交易 15 笔（$220.34），包含白名单外路径交易 14 笔（$368.50）。重叠总和与净利并非互斥机制分类，结构路由特征仅为链上执行拓扑事实，绝不能等同于机制利润证明。
4. 无法折算全盘钱包综合 PNL，原因是输入 basis 仅涵盖单笔交易观察到的 confirmed_gross_usd 与 gas_usd，未包含套利者账户全局资金成本、借贷利息、多笔捆绑 (Bundle) 贿赂支出或链下对冲损益。
5. 无法折算 qb+1 次区块可执行收益，原因是当前离线数据缺乏连续区块竞价排队回执与池子瞬时状态证明，无实证证明当前区块机会可被无损延展至下一区块提取。
6. 判据退化检查：所有机制类别未观测到小样本退化（已观测类别均满足样本门槛，未观测类别数量为 0）。

---

## 7. 衍生规则与后续证据需求 (Derived Rules & Evidence Requirements)

1. **借贷清算证明需求**: 必须具备协议回执事件证明，单纯调用借贷合约的 `FlashLoan` 事件绝不能作为清算依据。
2. **新池套利证明需求**: 必须具备同一池子的初始化事件 `creation_block` 且严格小于套利区块 `arb_block`，显式记录创建块龄（block age）。单纯代币新上线不等于新池套利。
3. **LST 汇率偏离证明需求**: 必须具备链上预言机或兑换率换算快照证明，单纯代币名称或 Symbol 含有 `LST` 严禁推断为 LST 套利。
4. **qb+1 连续性证据需求**: 需同区块排队回执、下区块瞬时池状态以及对手方撤单/再抢单日志，否则必须保持 `UNKNOWN`，严禁假定全量或归零。
