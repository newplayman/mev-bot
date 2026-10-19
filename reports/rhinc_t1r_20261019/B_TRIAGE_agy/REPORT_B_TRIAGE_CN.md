# RH Morpho 历史清算触发类型三分类裁决报告 (B_TRIAGE)

- **任务 ID**: `RH_INCREMENTAL_B_TRIAGE_POSTHOC`
- **执行时间**: 2026-10-19T11:27:19.517276+00:00
- **执行节点**: `http://192.168.3.111:8547`（Nitro v3.12.1，只读归档）
- **依据规范**: 
  - [`COVERAGE_ADVISOR_TOP3_CN.md`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/COVERAGE_ADVISOR_TOP3_CN.md) 第 1 名第②步
  - [`ADVISOR_REPLY_T1R_CN.md`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/ADVISOR_REPLY_T1R_CN.md) Q2 第 1 条
- **输入样本**: 
  - [`liquidations_scored.jsonl`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/liquidations_scored.jsonl)（7 日 36 笔）
  - [`B_shadow_agy/post_freeze_liquidations.jsonl`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/B_shadow/post_freeze_liquidations.jsonl) 与同目录 census 文件（合并去重后共 36 笔）

> **样本集合与顾问“36+20 笔”对账说明**：
> 1. 严格读取用户指定输入源：`liquidations_scored.jsonl`（7 日 36 笔）、`B_shadow_agy/post_freeze_liquidations.jsonl`（wsNET 冻结后审计 0 笔）及同目录 census 文件（791 个仓位健康度均大于 1.002，无清算），合并去重后样本为 **36 笔**。
> 2. 交叉核实顾问原文提及的“36+20 笔”成因：36 笔历史清算中，前 16 笔发生在区块 88634473（wsNET 最后一笔）及之前；自 88634473 之后至冻结块，全链其他 Morpho 市场共发生 **20 笔** 清算（16 + 20 = 36 笔）。顾问在撰写报告时将后 20 笔单列备注，本审计确认 36 笔已 100% 完整涵盖该 20 笔，无任何遗漏。

---

## 1. 核心分类汇总与决策指标

依据顾问原文裁决口径，对历史全量清算样本逐笔在 $N-1$ 块末执行 `eth_call liquidate` 进行三种判定：
- **① N−1 块末状态就可清算**：在 $N-1$ 块末状态和时间戳下即已满足欠健康条件；
- **② 只需推进到下一块时间戳**：$N-1$ 块末尚健康，但保持世界状态不变仅推进时间戳到新块时间戳即可清算（纯时间/利息累积/预言机时间衰减驱动）；
- **③ 必须等块内更新**：保持状态推进时间戳仍健康，必须依赖块内前置交易修改预言机或仓位状态后触发。

### 1.1 三分类统计表

| 触发类型分类 | 笔数 | 占比 | 业务含义与排队优势 |
|---|---:|---:|---|
| **① N−1 块末状态就可清算** | **11** | **30.56%** | **可提前预计算、提前离线签名**。在块边界到达前已完全确定，与主线 N−1 机会同属同一起跑线。 |
| **② 只需推进到下一块时间戳** | **23** | **63.89%** | **可提前基于预期时间戳预计算与签名**。仅依赖时间单调递增（1~2 秒计息），块边界后可直接争夺第一到达位。 |
| **③ 必须等块内更新** | **2** | **5.56%** | **无法在块首抢先执行**。必须在块内排在预言机更新交易之后（Backrun），受限于块内物理排序。 |
| **合计** | **36** | **100.00%** | 覆盖 7 日内全量去重清算样本 |

### 1.2 顾问第③步门槛核验（① + ② $\ge$ 50%）

> **顾问门槛原文（COVERAGE_ADVISOR_TOP3_CN.md §第 1 名.③）**：
> “三分类里 ①+② $\ge 50\%$ 才写 LLTV 0.385 三市场的 liquidate→单跳固定池→还款 适配器，池/代币白名单 + D′ 零税证明照 RH 主线口径。”

- **① + ② 合计笔数**: **34 笔**
- **① + ② 合计占比**: **94.44%**
- **门槛判定结论**: **【满足阈值】**（实测值 **94.44%** $\ge 50\%$）
- **指导含义**:
  历史样本中有高达 **94.44%** 的清算机会在 **$N-1$ 块末或仅推进时间戳** 的条件下即可完整判定，无需等待块内前置预言机交易。这与链上实际赢家 **27/36 笔（75.0%）集中落在 `tx_index = 1`** 的物理现象高度吻合，强力印证了“抢占块边界第一个到达（Index 1）具有决定性价值”。

---

## 2. 逐笔分类判定全景明细表

下表记录全量 36 笔清算样本在家庭节点只读 `eth_call` 模拟下的精准测定数据：

| 序号 | 区块 (N) | tx_index | 借款人 (前10位) | 目标市场 (前10位) | $\Delta t$ | N-1 判定 | 时间戳推进判定 | 最终分类 | 赢家 Caller |
|---|---:|---:|---|---|---:|---|---|---|---|
| 1 | `86652474` | 1 | `0x74aaa112...` | `0xaba3ac50...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x7961e142...` |
| 2 | `86749803` | 42 | `0x242c9fc3...` | `0x1a31d1c8...` | 0s | HEALTHY | HEALTHY | **③ 需等块内更新** | `0xf200edff...` |
| 3 | `87240602` | 1 | `0xffabd08c...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 4 | `87768392` | 1 | `0x3bdc22bc...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 5 | `87851006` | 1 | `0x3bdc22bc...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 6 | `87979840` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 7 | `88027243` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 8 | `88034603` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 9 | `88143321` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 10 | `88192231` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 11 | `88241099` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 12 | `88270906` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 13 | `88295252` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 14 | `88367089` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 15 | `88392295` | 1 | `0x22c2cbc1...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 16 | `88634473` | 1 | `0x9af8225e...` | `0xaa586d26...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0xc2d3eb02...` |
| 17 | `89075343` | 2 | `0xc2cb912c...` | `0x66306c08...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0x5ac9bc14...` |
| 18 | `89172394` | 4 | `0x53b45dae...` | `0x7e2d5d83...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0xd226cf47...` |
| 19 | `89268032` | 13 | `0x08cdc58e...` | `0x9b4b47cd...` | 1s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0xb95590b7...` |
| 20 | `89275997` | 1 | `0x6b19a3e2...` | `0x8b16891f...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0xb95590b7...` |
| 21 | `89464470` | 1 | `0x9d8e0fee...` | `0x919a9b6b...` | 1s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0x84412469...` |
| 22 | `89480026` | 7 | `0x9d8e0fee...` | `0x919a9b6b...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0x84412469...` |
| 23 | `89502998` | 4 | `0x9d8e0fee...` | `0x919a9b6b...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0x84412469...` |
| 24 | `89786598` | 1 | `0x9d8e0fee...` | `0x919a9b6b...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0x84412469...` |
| 25 | `89805770` | 1 | `0x9d8e0fee...` | `0x919a9b6b...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0x84412469...` |
| 26 | `89827955` | 3 | `0x9d8e0fee...` | `0x919a9b6b...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0x6bdfd79f...` |
| 27 | `90367338` | 1 | `0xa16ce4e0...` | `0x6e6762ae...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x5ac9bc14...` |
| 28 | `90377495` | 3 | `0x639d36b4...` | `0xf3524baf...` | 0s | UNHEALTHY | UNHEALTHY | **① N-1末已可清算** | `0xefded5c9...` |
| 29 | `91040688` | 1 | `0x17751da9...` | `0x6e6762ae...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x7961e142...` |
| 30 | `91269445` | 1 | `0x59a7d234...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0xc8530893...` |
| 31 | `91345510` | 1 | `0x59a7d234...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0xc8530893...` |
| 32 | `91444776` | 1 | `0x96ea0171...` | `0x8097c1d1...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x30e9a553...` |
| 33 | `91453568` | 1 | `0x5526fdeb...` | `0x6e6762ae...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x7961e142...` |
| 34 | `91618824` | 1 | `0xd570e86e...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x085b876d...` |
| 35 | `91745953` | 1 | `0xd570e86e...` | `0xc845da65...` | 1s | HEALTHY | UNHEALTHY | **② 需推进时间戳** | `0x30e9a553...` |
| 36 | `91911846` | 2 | `0x9e309c43...` | `0xe5a6d99c...` | 0s | HEALTHY | HEALTHY | **③ 需等块内更新** | `0xf200edff...` |

---

## 3. 技术方法、判定机制与数据缺口

### 3.1 判定方法（POSTHOC-lite 原理）

1. **环境与世界状态对齐**：
   - 使用只读归档节点在区块 $N-1$ 的固定状态下，调用 Morpho 合约 `0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010` 的原生 `liquidate((address,address,address,address,uint256),address,uint256,uint256,bytes)` 函数（Selector `0xd8eabcb8`）。
   - 传入真实发生的清算份额 `repaidShares`。
2. **两阶段精确探测**：
   - **阶段一（N-1 原生测定）**：在区块 $N-1$ 执行 `eth_call`。若 Morpho 回滚并返回 `execution reverted: position is healthy`（`0x08c379a0`），证实该仓位在 $N-1$ 块末依然处于健康状态；若返回代币转移失败（`transfer reverted`），证实已成功越过内部 `!isHealthy()` 安全闸门，判定为 **① N−1 块末状态就可清算**。
   - **阶段二（blockOverrides 时间戳推进测定）**：若阶段一为健康，则在 $N-1$ 状态基础上注入 `blockOverrides: {"time": hex(T_N)}`，将区块时间推进到新块实际时刻 $T_N$（$\Delta t = T_N - T_{N-1}$，通常为 1 秒）。若推进后脱离健康状态、触发 `transfer reverted`，证实该笔清算系因单调利息累积或时间衰减跨越临界点，判定为 **② 只需推进到下一块时间戳**。
   - **阶段三（归因排查）**：若推进时间戳后依然健康，则必定依赖块内前置交易修改预言机或抵押/债务状态，判定为 **③ 必须等块内更新**，并对块内 $0 \le \text{index} < \text{tx\_index}$ 交易进行归因。

### 3.2 严格口径与边界声明

1. **赢家利润属于竞争者**：
   历史清算中赢家获取的清算奖励（毛折价）完全属于链上实际清算者（如 `0x085b87...`、`0x7961e1...` 等），**严禁记为我方收益或预期收益**。
2. **到达位置可达性标记为 `UNKNOWN`**：
   虽然证明了 ①+② 类清算在块边界前可完成计算与签名，但只读 HTTP 归档节点无法提供我方交易物理排队早于在位赢家的任何证据；**严禁将分类结果直接换算为我方实盘胜率**。
3. **数据完整性与合规性**：
   全过程单并发串行，请求间隔严格保持 $\ge 0.42\text{ s}$；累计发出只读 RPC 调用 **218 次**，所有请求与响应明细实时记录在 [`rpc_log.jsonl`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/B_TRIAGE/rpc_log.jsonl)。零私钥、零广播、零修改输入文件。

---

## 4. 实际执行命令与退出码

本任务由独立分析脚本执行完成，实际执行命令与退出状态如下：

```bash
# 启动 B_TRIAGE 判定执行脚本
python3 reports/rhinc_t1r_20261019/B_TRIAGE/run_triage.py

# 退出码
echo $?
0
```

**执行状态**: `TASK_STATUS: DONE`
