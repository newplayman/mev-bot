# T008 调用者与合约二分图暴露图谱审查报告 (Caller-to-Contract Bipartite Exposure Map)

> **文档属性与交付声明**
> - **作者角色**: worker
> - **交付状态**: `DELIVERED` (待 Primary 独立复核，严禁伪造 Primary 审批)
> - **生成时间**: 2026-10-08T07:38:08+00:00
> - **工作原则**: 恪守第一性原理与 KISS 原则；禁止预先写死任何结论性句子，所有结论由判据变量拼装并随数据翻转；客观接受负面发现；禁止使用无数值支撑的形容词，所有结论严格附带量化数值与差值（delta）；退化判据显式标记 `DEGENERATE` 并独立报告。

---

## 一、 输入数据与产物 SHA256 指纹清单

### 1.1 只读输入源指纹
| 文件名 | 路径 | SHA256 校验和 |
|---|---|---|
| `T005_basis.jsonl` | `mev-bot-artifacts/ops/t2/census/T005_basis.jsonl` | 2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1 |
| `primary_independent_cycle_routes.json` | `mev-bot-artifacts/ops/t2/census/T008_offline_wholecycleinventory/primary_independent_cycle_routes.json` | efc071dbe2d2aec398378087e89692bb5e173e60c1bb6bb2c46a179b614a74c8 |

### 1.2 脚本与测试代码指纹
| 文件名 | 路径 | SHA256 校验和 |
|---|---|---|
| `t008_caller_contract_exposure_map.py` | `tools/chain_census/t008_caller_contract_exposure_map.py` | 5b535376d8944e89868b5c9848fd228ba6e08dc6377704c9a6ec1a8ba814d4d2 |
| `test_t008_caller_contract_exposure_map.py` | `tools/chain_census/test_t008_caller_contract_exposure_map.py` | 5b5a288cc33f81d6171f1ebc77b9d14c16d3a3149fd8a6a8f743320eec1b9e83 |

### 1.3 交付产物指纹
| 产物文件 | 路径 | SHA256 校验和 |
|---|---|---|
| `input_sha256_manifest.json` | `mev-bot-artifacts/ops/t2/census/T008_offline_callercontractmap/input_sha256_manifest.json` | 1fd421b4dbaf285e4561886e33c716b007ab4bf5e0f6078ea0fdf44a75d25248 |
| `t008_caller_contract_exposure_map.json` | `mev-bot-artifacts/ops/t2/census/T008_offline_callercontractmap/t008_caller_contract_exposure_map.json` | bea6cf7c648fdb218bec9da8db2b9aecaed062fcc79ec4b0959a09be4e4fa48c |
| `worker_delivery.json` | `mev-bot-artifacts/ops/t2/census/T008_offline_callercontractmap/worker_delivery.json` | b6f65d218d6f8d5b9f36b3fc12bbc4238c237b1069d16f743a2684bc29728496 |

---

## 二、 二分图暴露分析核心量化事实与守恒验证

### 2.1 全样本基础统计与角色分离 (Typed Role Separation)
基于 `T005_basis.jsonl` 全部 12,403 笔已确认套利交易（confirmed/SINK basis），构建调用发起方（`invoker_from`）至被调用目标合约（`invoker_to`）的有向二分图：

- **总交易笔数 (total_tx)**: `12403`
- **独立调用发起方 (distinct_from)**: `968` 个有效 20 字节十六进制地址
- **独立目标合约 (distinct_to)**: `323` 个有效 20 字节十六进制地址
- **地址格式缺损与空地址统计**: `invalid_from = 0, invalid_to = 0`，无任何空地址或格式畸变回退。
- **相同 Hex 字符串重合地址 (same_hex_count)**: `232` 个地址在基准交易中既作为 `from` 发起交易，又作为 `to` 接收调用。
- **类型化角色分离 (Typed Bipartite Nodes)**: 在二分网络中，相同 hex 地址按照 `(from, addr)` 与 `(to, addr)` 维持严格独立角色。图网络总类型化节点数 = `968 + 323 = 1291`。
- **独立有向边总数 (distinct_edges)**: `980` 条唯一 `(from, to)` 拓扑连接。

> **因果与实体界定准则 (Causal & Identity Boundaries)**:
> 1. **公共入口点关联 (Common Entrypoint Only)**: 拓扑边重合或共享 `to` 合约仅代表不同交易调用了同一个链上合约入口，**绝不构成**同一控制实体（same entity）、同一部署字节码（deployment bytecode）或经济独立控制者（economically independent controller）的证据。
> 2. **无协同关系假设**: 共享接收地址无法区分协同、同控制者或非协同行为；本任务未提供触发与回跑的完整因果资料。
> 3. **样本偏差声明**: 本数据集仅为已确认套利的入选样本（arbitrage-selected population），并非包含全网喷洒尝试（all spray attempts）、出块成功率或全网 Gas 频率的全局全景。

### 2.2 弱连通分量与资金守恒严格验证 (Conservation Verification)
网络被分解为独立弱连通分量（Weakly Connected Components），对分量内部交易去重求和，并与全局基准指标进行精确差值校验：

- **独立连通分量总数**: `316` 个分量。
- **交易笔数守恒**: 基准总交易 `12403` 笔，各分量独立交易并集总和 `12403` 笔，差值 `delta_tx = 0` (精确为 0)。
- **已知净收益金额守恒 (Decimal 精度 >= 50)**: 基准已知总收益 `2081.6022120788486968781186 USD`，各分量已知收益求和 `2081.6022120788486968781186 USD`，差值 `delta_known_net = 0E-22 USD` (精确为 0，无任何浮点损失)。
- **未知资金交易笔数守恒**: 基准未记录金额交易 `149` 笔，各分量未知金额交易总和 `149` 笔，差值 `delta_unknown_count = 0` (精确为 0)。
- **交易唯一性与财务冲突**: 唯一 Hash 计入一次，组件汇总无边与节点的重复计算（no edge+node cash double add）。重复哈希财务冲突校验为 0 笔冲突。

### 2.3 度分布特征 (Degree Distributions)

#### (1) 每个目标合约关联的独立调用方数 (Distinct `from` per Contract)
| 关联调用方数 (In-degree) | 合约数量 (Count of Contracts) |
|---|---|
| 1 | 281 |
| 2 | 7 |
| 3 | 5 |
| 4 | 5 |
| 5 | 3 |
| 6 | 4 |
| 7 | 3 |
| 9 | 2 |
| 10 | 3 |
| 11 | 2 |
| 15 | 1 |
| 16 | 1 |
| 19 | 1 |
| 20 | 2 |
| 35 | 1 |
| 39 | 1 |
| 356 | 1 |

#### (2) 每个调用方调用的独立目标合约数 (Distinct Contract per `from`)
| 调用的目标合约数 (Out-degree) | 调用方数量 (Count of Callers) |
|---|---|
| 1 | 957 |
| 2 | 10 |
| 3 | 1 |

---

## 三、 核心 Hub 与调用主体暴露清单

### 3.1 目标合约 Hub 暴露 Top 20 (按 distinct_from 降序、tx 降序、known_cash 降序)
公开链上地址不进行脱敏处理：

| 排名 | 目标合约地址 (`to`) | 独立调用方 (`distinct_from`) | 交易笔数 (`tx`) | 已知净收益 (`known_cash` USD) | 未知金额笔数 (`unknown_cash`) |
|---|---|---|---|---|---|
| 1 | `0x076b36019cfb1604ae452a31fafda70dea87fbb0` | 356 | 860 | 23.81103257731842887540 | 30 |
| 2 | `0xb0550000024e2810b8e9e7b81b86df4ac5a3d5e0` | 39 | 240 | 53.9757090700641541530 | 0 |
| 3 | `0x4df16ff5763a4ffbad8d9dd53dd8b73ed072dada` | 35 | 48 | 41.549674662604855573 | 0 |
| 4 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 20 | 775 | 4.502385705442775811666 | 0 |
| 5 | `0xb5e643d7e30846c45ac605aa92eecbce88f19cf5` | 20 | 30 | 5.908562069170426375 | 0 |
| 6 | `0x65050a9b7e5075a2ba5ced7b1b64ee66262c40dc` | 19 | 38 | 0 | 38 |
| 7 | `0x28c14d5d39752f65f645681c1e22cb9993f075e5` | 16 | 158 | 1.24127860279099726011 | 0 |
| 8 | `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb` | 15 | 734 | 20.198708699968285519952 | 0 |
| 9 | `0x0737c55391e50372cc30485895ad749d0f02727a` | 11 | 135 | 1.76167105286495688993 | 0 |
| 10 | `0x62fc80823e766e4cc7cce3ca745d6bb39fbcf4ca` | 11 | 34 | 16.503703534205719164 | 1 |
| 11 | `0x29b38f0ef2eea4c4f46844769be35a3edf8312df` | 10 | 90 | 3.38327001129125533206 | 0 |
| 12 | `0x28df563f52cd1e94c25cecb8947aed5ac091d181` | 10 | 84 | 18.8798762786300552847 | 0 |
| 13 | `0x1dbe78ed0206045925b63b549fc630f8efa136c1` | 10 | 11 | 2.29901061856433843 | 0 |
| 14 | `0x18bb4b6c4c5ae985d94eb28d81144beacdd8cc52` | 9 | 245 | 1.782268504997319270111 | 1 |
| 15 | `0x72901a86a8470cb55c97b450d76ca07da2179768` | 9 | 9 | 0.0643868227142954709 | 0 |
| 16 | `0x81902740ce67f686ee351161a3e17a3e42f1bf8c` | 7 | 249 | 4.53733567317807559908 | 0 |
| 17 | `0x720756df677d4ee25a59bba43b318e382bb3ba1e` | 7 | 46 | 9.5411053032365940162 | 0 |
| 18 | `0xb6066e4ecc9524891673a4598455a7aa3e9fe216` | 7 | 31 | 0.2697675351348613562 | 2 |
| 19 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 6 | 1548 | 37.86906473274060274892 | 0 |
| 20 | `0xd4cdaf16504275512fba5ddda17dc70f0a5a40c1` | 6 | 174 | 8.2780022610624041405 | 0 |

### 3.2 调用源暴露 Top 20 (按 distinct_to 降序、tx 降序、known_cash 降序)

| 排名 | 调用发起方地址 (`from`) | 独立目标合约 (`distinct_to`) | 交易笔数 (`tx`) | 已知净收益 (`known_cash` USD) | 未知金额笔数 (`unknown_cash`) |
|---|---|---|---|---|---|
| 1 | `0x4ee161981c3d7125ce398825c8b68c047117c5fc` | 3 | 35 | 0.0577453901858893081 | 25 |
| 2 | `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1` | 2 | 1584 | 25.869276354129218027692 | 0 |
| 3 | `0x337c2539784f42bdf989ba8bb03d20a95c4b1b6e` | 2 | 287 | 7.61522311734664337223 | 0 |
| 4 | `0x2440ba5f84f72bd1bac770fcdcac0df1633f306f` | 2 | 201 | 6.60758048293250658316 | 0 |
| 5 | `0x296872b0b966ca2082a34c3c8095bb0e21aabc81` | 2 | 87 | 7.92183846371095158013 | 0 |
| 6 | `0xbb95d6c3a597c6b4c88863b5a408d50920390a21` | 2 | 68 | 2.3201060094039667435 | 0 |
| 7 | `0x075a233d2079dd2ae84db4a80a1920d623940c3d` | 2 | 22 | 0.91793608553539897216 | 0 |
| 8 | `0xeac72e85461d7497e37169d05c4e0db53decd1cf` | 2 | 9 | 0.419688401929019617075 | 0 |
| 9 | `0x6077bf739d5514a52c02d93175580a6be7e027ff` | 2 | 6 | 4.060457984789837097 | 0 |
| 10 | `0x0258c63f5f320f5c866c40111bafb6a40563d9c5` | 2 | 5 | 2.015560847836206789 | 0 |
| 11 | `0x32a3fc106f77300524dc2dc4d5e672ef08615391` | 2 | 4 | 0 | 4 |
| 12 | `0x6a753d7b9ffaa480daf4b415a57c592e667de6d1` | 1 | 297 | 1.58678186211001094192 | 0 |
| 13 | `0x05e66e1ca3b95fc7338f27df0755b543c5b65517` | 1 | 242 | 1.49629156651152226661 | 0 |
| 14 | `0x36af22df5fd3cc170a80fbd7d4f33ecfb74b211d` | 1 | 237 | 0.87388516405371142865 | 0 |
| 15 | `0xc23a70b2784b0af0df4dddf1703785a74ba2e702` | 1 | 208 | 1.21751904917271650866 | 0 |
| 16 | `0x2411b1e3cc0840aff6b3a28d8bf237855009efa4` | 1 | 207 | 0.82998963588584332303 | 0 |
| 17 | `0x0dce728253f2ee31bf1a82b68713e29350fd1b45` | 1 | 129 | 4.5748988746654753875 | 0 |
| 18 | `0x9d63e82da6c04f9ea2321486bd3223889850ca34` | 1 | 60 | 0.93181894749431125978 | 0 |
| 19 | `0x9d1c18e085059c9dfe5fa960137517eb30895d73` | 1 | 50 | 0.2935523742367627143 | 0 |
| 20 | `0x6dfcac55d2c5e82ab63f5b7c982e53da60d243c4` | 1 | 50 | 0.27522684992487272511 | 0 |

---

## 四、 82 个候选闭合环路与流动性池上下文 (Pool Context) 关联比对

### 4.1 评估方法与边界声明
针对从 `primary_independent_cycle_routes.json` 筛选出的全部 82 个闭合候选环路（筛选条件: `metadata >= 3`, `from <= 5`, `n >= 5`）：
1. **精确环路统计 (Exact Route)**: 仅统计交易池集合与候选环路完全一致的交易笔数 (`exact_n`)、调用方集合 (`exact_from`)、目标合约集合 (`exact_to`) 及已知收益。
2. **池上下文扩展 (Pool Context Expansion)**: 提取候选环路涉及的所有池地址并集，在全样本基准交易中检索所有与该池集合发生交互的交易集合 (`context_tx`)，统计其上下文调用方数 (`context_from`)、上下文目标合约数 (`context_to`) 及上下文最大合约入口份额 (`top_hub_share`)。
3. **资金未分配保留 (Unallocated Cash)**: 环路净资金在池上下文层面保持 unallocated，不人为分摊给池上下文相关的合约。
4. **无因果外推与触发机制未知**: T006e 证据仅证明存在“共享入口点”拓扑特征，具体的链上触发机制与优先权分配仍为 `UNKNOWN`，严禁推断未来发送者许可、调用者白名单或源钩子权限。

### 4.2 核心量化发现 (定量对比，无形容词替代)
- **总候选环路数**: `82` 个。
- **退化候选判定 (Degenerate Status)**: `exact_n < 5` 或 `context_tx == 0` 的候选数为 `0` 个，全部 82 个样本均为有效样本。
- **精确路径调用方分布**: 82/82 (100.0%) 的精确候选环路调用方数均满足 `from <= 5`（均值为 3.96 个调用者，最小 1 个，最大 5 个）。
- **池上下文调用方扩展现象**: 在关联到池上下文后：
  - 仅有 `0` 个环路保持 `context_from <= 5` (占比 0.0%)。
  - 多达 `79` 个环路的上下文调用方数剧增至 `context_from > 20` (占比 96.34%)。
  - 最大上下文调用方数达到 358 个（Candidate #7），上下文交易笔数高达 863 笔。
- **量化推论**: 表面上的“低调用者孤立环路 (from <= 5)”是狭窄路径拓扑过滤下的局部假象；在底层资金池视角下，96.34% 的环路构件均深植于高度竞争、高频共享的公开池交互环境中。

### 4.3 全部 82 个候选环路完整对照清单 (严格不截断)

| # | 池数 | 精确N | 精确From | 精确To | 精确已知收益($) | 上下文Tx | 上下文From | 上下文To | 最大入口合约 (Top Hub) | 最大入口份额 | 退化状态 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 3 | 5 | 5 | 5 | 0.153571800125564177 | 305 | 124 | 112 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.229508 | NORMAL |
| 2 | 3 | 5 | 5 | 5 | 0.2821484235608322689 | 687 | 239 | 184 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.147016 | NORMAL |
| 3 | 3 | 7 | 5 | 1 | 0.0209889169077937928 | 845 | 206 | 187 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.059172 | NORMAL |
| 4 | 3 | 5 | 5 | 5 | 2.9433018599885524184 | 325 | 183 | 135 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.120000 | NORMAL |
| 5 | 3 | 5 | 5 | 5 | 0.332660905887414426 | 665 | 225 | 204 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.043609 | NORMAL |
| 6 | 3 | 23 | 4 | 4 | 0.1584668940699963508 | 255 | 112 | 88 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.137255 | NORMAL |
| 7 | 3 | 5 | 5 | 5 | 0.1053820464150641774 | 863 | 358 | 182 | `0x076b36019cfb1604ae452a31fafda70dea87fbb0` | 0.190035 | NORMAL |
| 8 | 3 | 6 | 5 | 5 | 1.042983189188362918 | 839 | 225 | 205 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.057211 | NORMAL |
| 9 | 4 | 6 | 3 | 3 | 0.157853953475943803 | 124 | 82 | 65 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.145161 | NORMAL |
| 10 | 3 | 17 | 1 | 1 | 19.07789737539910066 | 73 | 22 | 18 | `0x09ed3ef743c9eae50070615c852c6d378b8ce69a` | 0.424658 | NORMAL |
| 11 | 3 | 14 | 1 | 1 | 8.2297521504413590 | 64 | 9 | 9 | `0x09ed3ef743c9eae50070615c852c6d378b8ce69a` | 0.484375 | NORMAL |
| 12 | 3 | 5 | 2 | 1 | 0.389030353012743156 | 257 | 126 | 94 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.175097 | NORMAL |
| 13 | 3 | 6 | 3 | 3 | -0.0031424678534035663 | 230 | 108 | 68 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.113043 | NORMAL |
| 14 | 3 | 6 | 4 | 4 | -0.01697648014847388505 | 104 | 33 | 27 | `0x05e66e1ca3b95fc7338f27df0755b543c5b65517` | 0.221154 | NORMAL |
| 15 | 3 | 6 | 2 | 2 | 0.0331436954807845435 | 639 | 222 | 177 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.151800 | NORMAL |
| 16 | 3 | 14 | 5 | 5 | 0.0297529292187269314 | 116 | 31 | 26 | `0x05e66e1ca3b95fc7338f27df0755b543c5b65517` | 0.215517 | NORMAL |
| 17 | 3 | 8 | 2 | 2 | 0.0314900770051053393 | 265 | 102 | 69 | `0x4e003d16e066c93b3b868557eeff85894d7984f6` | 0.332075 | NORMAL |
| 18 | 3 | 7 | 4 | 3 | 0.1064614424588072870 | 849 | 207 | 187 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.065960 | NORMAL |
| 19 | 4 | 6 | 4 | 3 | 2.564546516672723458 | 42 | 22 | 17 | `0x81902740ce67f686ee351161a3e17a3e42f1bf8c` | 0.428571 | NORMAL |
| 20 | 3 | 5 | 2 | 2 | -0.022971657513411074 | 113 | 42 | 34 | `0x05e66e1ca3b95fc7338f27df0755b543c5b65517` | 0.194690 | NORMAL |
| 21 | 3 | 6 | 4 | 4 | 3.403611317899260218 | 113 | 68 | 53 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.203540 | NORMAL |
| 22 | 3 | 5 | 5 | 5 | 0.149043839666151704 | 628 | 214 | 194 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.044586 | NORMAL |
| 23 | 3 | 6 | 5 | 4 | 1.950680417248184689 | 144 | 96 | 75 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.152778 | NORMAL |
| 24 | 3 | 5 | 5 | 5 | 0.47545071191195766 | 2227 | 578 | 252 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.153570 | NORMAL |
| 25 | 3 | 5 | 3 | 2 | 0.134394140147652406 | 359 | 173 | 130 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.130919 | NORMAL |
| 26 | 3 | 5 | 5 | 4 | 0.1919101501449231093 | 1162 | 296 | 216 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.129948 | NORMAL |
| 27 | 3 | 5 | 3 | 3 | 0.0227765506235920217 | 166 | 92 | 59 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.162651 | NORMAL |
| 28 | 3 | 5 | 5 | 5 | 0.2260705233579059236 | 2168 | 556 | 249 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.157749 | NORMAL |
| 29 | 3 | 5 | 5 | 5 | 1.24476784506063574 | 1038 | 264 | 217 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.081888 | NORMAL |
| 30 | 3 | 9 | 4 | 5 | 0.2588173199159896182 | 385 | 130 | 118 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.290909 | NORMAL |
| 31 | 3 | 5 | 3 | 3 | 0.0385669928742817007 | 544 | 192 | 140 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.104779 | NORMAL |
| 32 | 3 | 6 | 2 | 2 | 0.0206623367395979684 | 223 | 78 | 50 | `0x4e003d16e066c93b3b868557eeff85894d7984f6` | 0.363229 | NORMAL |
| 33 | 3 | 5 | 4 | 4 | 0.369415282838180122 | 840 | 354 | 180 | `0x076b36019cfb1604ae452a31fafda70dea87fbb0` | 0.188095 | NORMAL |
| 34 | 3 | 5 | 5 | 5 | 0.225552214844282646 | 759 | 285 | 194 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.184453 | NORMAL |
| 35 | 3 | 5 | 5 | 5 | 0.094773303914376334 | 830 | 222 | 204 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.056627 | NORMAL |
| 36 | 3 | 5 | 5 | 5 | 1.725786121361836073 | 1030 | 330 | 191 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.240777 | NORMAL |
| 37 | 3 | 6 | 5 | 5 | 0.507769803506479223 | 163 | 93 | 72 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.134969 | NORMAL |
| 38 | 3 | 11 | 1 | 1 | 0.312831772303228358 | 2285 | 584 | 255 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.154923 | NORMAL |
| 39 | 3 | 5 | 1 | 1 | 0.185475689859930894 | 2178 | 558 | 250 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.161157 | NORMAL |
| 40 | 3 | 6 | 5 | 5 | 0.139972210858625853 | 105 | 49 | 37 | `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb` | 0.238095 | NORMAL |
| 41 | 3 | 5 | 5 | 5 | 12.26791873527009548 | 1169 | 300 | 224 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.072712 | NORMAL |
| 42 | 3 | 5 | 4 | 4 | 0.3732070060855616575 | 687 | 238 | 184 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.165939 | NORMAL |
| 43 | 3 | 5 | 5 | 5 | 3.666313628008172405 | 529 | 227 | 138 | `0x1e7f0968bf0ad273d4edc75debc8bae037b0ad2c` | 0.126654 | NORMAL |
| 44 | 3 | 13 | 3 | 2 | 0.1428446292656120925 | 956 | 300 | 163 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.241632 | NORMAL |
| 45 | 3 | 5 | 3 | 3 | 0.125355366847742908 | 2531 | 613 | 256 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.149743 | NORMAL |
| 46 | 3 | 5 | 5 | 5 | 0.178378990643370075 | 753 | 286 | 196 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.139442 | NORMAL |
| 47 | 4 | 9 | 2 | 2 | 0.780660126731919227 | 2455 | 597 | 259 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.161711 | NORMAL |
| 48 | 3 | 5 | 5 | 5 | 0.0249639532028454411 | 117 | 85 | 60 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.145299 | NORMAL |
| 49 | 3 | 5 | 5 | 5 | 0.1170054151789644091 | 1207 | 399 | 202 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.217896 | NORMAL |
| 50 | 3 | 15 | 4 | 4 | 0.2394701631759642805 | 620 | 228 | 140 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.304839 | NORMAL |
| 51 | 3 | 5 | 5 | 5 | 0.60948533269904331 | 1115 | 299 | 185 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.292377 | NORMAL |
| 52 | 3 | 6 | 4 | 4 | 0.1064076676691449646 | 8 | 6 | 6 | `0xc23a70b2784b0af0df4dddf1703785a74ba2e702` | 0.250000 | NORMAL |
| 53 | 3 | 5 | 4 | 4 | 0.0878848142626783217 | 248 | 140 | 75 | `0x076b36019cfb1604ae452a31fafda70dea87fbb0` | 0.181452 | NORMAL |
| 54 | 3 | 5 | 5 | 5 | 1.3806173685366641074 | 272 | 108 | 72 | `0x4e003d16e066c93b3b868557eeff85894d7984f6` | 0.323529 | NORMAL |
| 55 | 3 | 5 | 3 | 3 | 0.0399004552920193818 | 291 | 151 | 99 | `0xc23a70b2784b0af0df4dddf1703785a74ba2e702` | 0.085911 | NORMAL |
| 56 | 3 | 5 | 5 | 3 | 0.7099089711783278286 | 40 | 22 | 14 | `0xd4cdaf16504275512fba5ddda17dc70f0a5a40c1` | 0.200000 | NORMAL |
| 57 | 3 | 6 | 4 | 3 | 0.876098196624401166 | 2221 | 565 | 252 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.157136 | NORMAL |
| 58 | 3 | 5 | 5 | 5 | 0.294729362972665748 | 887 | 245 | 211 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.058625 | NORMAL |
| 59 | 3 | 5 | 3 | 1 | 0.0273100219886685364 | 392 | 158 | 88 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.168367 | NORMAL |
| 60 | 4 | 5 | 4 | 4 | 0.0189106594259212906 | 154 | 73 | 52 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.246753 | NORMAL |
| 61 | 4 | 6 | 3 | 3 | 0.7128701781311901525 | 9 | 6 | 6 | `0xd4cdaf16504275512fba5ddda17dc70f0a5a40c1` | 0.444444 | NORMAL |
| 62 | 3 | 5 | 5 | 3 | -0.0373217067541348198 | 895 | 317 | 205 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.081564 | NORMAL |
| 63 | 3 | 5 | 4 | 3 | 0.049030691968657316 | 2392 | 585 | 254 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.151338 | NORMAL |
| 64 | 3 | 5 | 4 | 5 | 0.159117149200773221 | 2220 | 557 | 252 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.156757 | NORMAL |
| 65 | 4 | 6 | 4 | 3 | 0.142441051813021824 | 119 | 50 | 40 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.235294 | NORMAL |
| 66 | 3 | 5 | 5 | 3 | 0.2378103688290653094 | 2431 | 601 | 254 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.148910 | NORMAL |
| 67 | 3 | 6 | 1 | 2 | 0.079400783362309928 | 295 | 122 | 76 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.284746 | NORMAL |
| 68 | 3 | 7 | 5 | 5 | 0.180898644020463353 | 357 | 118 | 106 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.316527 | NORMAL |
| 69 | 3 | 7 | 5 | 5 | 0.0134238584147290881 | 2177 | 555 | 249 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.158016 | NORMAL |
| 70 | 3 | 5 | 5 | 5 | 1.197072416702083878 | 876 | 233 | 204 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.054795 | NORMAL |
| 71 | 3 | 7 | 4 | 3 | 0.0816824627155756915 | 2228 | 567 | 252 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.158887 | NORMAL |
| 72 | 3 | 6 | 4 | 2 | 0.0984511743535730043 | 2191 | 562 | 252 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.159744 | NORMAL |
| 73 | 3 | 6 | 3 | 2 | 0.302812804098648014 | 2180 | 557 | 251 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.157798 | NORMAL |
| 74 | 4 | 10 | 5 | 1 | 0.3908115739037065875 | 1263 | 410 | 209 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.141726 | NORMAL |
| 75 | 4 | 7 | 2 | 1 | 0.169540658665773547 | 2505 | 584 | 255 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.148902 | NORMAL |
| 76 | 3 | 6 | 3 | 3 | -0.3579302103786602305 | 2162 | 555 | 250 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.157724 | NORMAL |
| 77 | 3 | 5 | 4 | 3 | 0.229002372115837983 | 128 | 99 | 86 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.062500 | NORMAL |
| 78 | 3 | 5 | 4 | 4 | 0.163253550101577060 | 2326 | 570 | 251 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.154342 | NORMAL |
| 79 | 3 | 6 | 5 | 4 | 0.058231594814537359 | 407 | 183 | 113 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.218673 | NORMAL |
| 80 | 3 | 5 | 3 | 3 | 0.047936647304853586 | 210 | 78 | 50 | `0x4e003d16e066c93b3b868557eeff85894d7984f6` | 0.385714 | NORMAL |
| 81 | 3 | 5 | 5 | 4 | 0.625700129230667023 | 619 | 274 | 165 | `0x6c9c7c9cb0995b018cb19065db44f85da39c16af` | 0.138934 | NORMAL |
| 82 | 3 | 5 | 3 | 1 | 0.0204522680678678738 | 1087 | 395 | 195 | `0xa7dfebddcb3de3d74f729ac3e75e2592e77c4645` | 0.165593 | NORMAL |

---

## 五、 自动化单元测试执行实录

```text
test_bipartite_edge_duplicate_unique (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_bipartite_edge_duplicate_unique)
Verify unique edge set in bipartite graph equals 980. ... ok
test_component_cash_conservation (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_component_cash_conservation)
Verify exact conservation of transactions and financial sum across all connected components. ... ok
test_decimal_precision (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_decimal_precision)
Verify precision >= 50 is maintained without floating point drift. ... ok
test_duplicate_financial_conflict_reject (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_duplicate_financial_conflict_reject)
Verify parser rejects duplicate transaction records with conflicting financial amounts. ... ok
test_eighty_two_candidate_routes_coverage (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_eighty_two_candidate_routes_coverage)
Verify 82 qualified candidate routes are all processed without forced truncation. ... ok
test_multiple_contracts_per_from (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_multiple_contracts_per_from)
Verify degree distribution of contracts called per sender. ... ok
test_no_empty_addresses (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_no_empty_addresses)
Verify all basis records have valid 20-byte non-empty addresses. ... ok
test_same_contract_multiple_from_not_controller (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_same_contract_multiple_from_not_controller)
Verify contract hubs aggregate multiple senders without implying shared ownership/controller. ... ok
test_samehex_typed_from_to_separate (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_samehex_typed_from_to_separate)
Verify that identical hex strings appearing as both sender and contract are kept separate in typed bipartite graph. ... ok
test_sourcebytes_sha_actualfiles (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_sourcebytes_sha_actualfiles)
Verify actual file SHA256 hashes match expectations. ... ok
test_unknown_records_not_zero (tools.chain_census.test_t008_caller_contract_exposure_map.TestCallerContractExposureMap.test_unknown_records_not_zero)
Verify unknown cash records are conserved and non-zero. ... ok

----------------------------------------------------------------------
Ran 11 tests in 0.309s

OK
```

---

## 六、 Worker 判据拼装裁决与 STOPwrites 状态

```json
{
  "bipartite_conservation": "CONSERVED (delta_tx=0, delta_known_net=0E-22, delta_unknown=0)",
  "role_separation": "TYPED_ROLE_SEPARATION_VERIFIED (same_hex_count=232, invalid_from=0, invalid_to=0)",
  "candidate_routes": "CANDIDATE_ROUTE_CONTEXT_EXPANDED (candidates=82, degen=0, context_from_gt20=79/82)"
}
```

- **二分图守恒判据**: `CONSERVED (delta_tx=0, delta_known_net=0E-22, delta_unknown=0)`
- **角色分离判据**: `TYPED_ROLE_SEPARATION_VERIFIED (same_hex_count=232, invalid_from=0, invalid_to=0)`
- **候选环路扩展判据**: `CANDIDATE_ROUTE_CONTEXT_EXPANDED (candidates=82, degen=0, context_from_gt20=79/82)`
- **Worker 交付状态**: `DELIVERED` (见 `worker_delivery.json`)。
- **写入停机声明 (STOPwrites)**: 所有允许代码、单元测试、交付产物与审查报告均已完成闭环校验，worker 执行完毕并停止一切写入，等待 Primary 独立再评估。


二级限定：本任务只核invoker_to接收地址，未查字节码，文内“合约/公共入口/EOA”的名称不证明地址类型。323接收地址与82共享池上下文原始账全部独核相同，不证明实际控制者或触发机制。金额守恒是样本分组守恒，不钱包资金守恒。11pytest主复跑.32s，worker裁决字符串不采，模型身份未独核。
