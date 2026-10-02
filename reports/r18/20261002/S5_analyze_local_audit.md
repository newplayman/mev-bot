# 本地预筛校准分析报告 (Local Prescreen Audit Report)

- **审计行数 (= 实际送 eth_call 的信号)**: 274626
- **加性余量参数**: `m_abs` = $0.0200, `m_bps` = 5.00 bps (margin = max(m_abs, m_bps/1e4 x size_usd))
- **净利判定阈值**: `min_net_profit_usd` = $0.0300；本地不可信(local_ok=false)一律按放行计
- **阈值登记 (R20-S8)**: 阈值 $0.03 为事先登记（run_summary.json 记录的会话运行阈值）。

- **判定规则 (R20-LPON-FIX2)**: 每行的放行/丢弃就是 `local_quote.prescreen_decide` 对该行给出的决策 (同一函数、同一参数；hooked 策略 = `drop`，窗口年龄上限 = 0s)，G3 召回与 G6 放行率都按它计，与 `--local-prescreen on` 的真实规则一致。

## 1. 门槛判定标准 (Gate Thresholds)

| 门槛 | 指标 | 要求 |
|---|---|---|
| **G2** | 毛利误差 \|Δgross\| (仅 local_ok 且链上 ok 且同 (dir,size) 点可得的行)；**R20-LQ2: 判定只用 clean 行 = 两腿池在信号块内均无后续 swap**；全量口径 p99 仅作参考；无 clean 行 (如旧文件无该字段) = N/A，不算通过；**注意: 同步报价路径下 clean 口径偏宽，仅 async 报价下可信；会话 run_summary 的 async_quoting=false 时 G2 clean 判 N/A** (审计行写入时阻塞的 eth_call 期间没有新日志进来，later 标记基本全是 False)，应在 async_quoting 会话上解读 | clean p99 ≤ 3.0 bps 且 clean p99 ≤ $0.03 |
| **G3** | 链上净利 ≥ $0.10 召回率 | Recall ≥ 95.0%，Wilson 95% 下界 ≥ 90.0% |
| **G6** | 放行率 (分母 = 全部审计行，不可信计放行；**R20-LPON-FIX 口径变更: 丢弃候选 (UNSUPPORTED_V2_FACTORY / V4_HOOKS_NONZERO / UNSUPPORTED_V3_VARIANT) 判 drop 后计算**，on 模式本来就丢弃它们；旧口径 (候选计放行) 作参考并列) | Pass Rate ≤ 8.0% |
| **G7** | 本地估算耗时 (仅 local_ok 行) | p99 ≤ 5.0 ms |
| **样本量** | 正样本不足规则 | 链上净利 ≥ $0.10 样本数 n < 30 不下结论 (`INSUFFICIENT_SAMPLES`) |

## 2. 各层统计与判定结果 (Stratified Results)

| 分层 | 行数 | local_ok | 不可信 | 链上ok | Δ样本(全量) | Δgross p50 (bps) | 全量 p99 (bps, 参考) | clean 样本 | **G2 clean p99 (bps)** | clean p99 ($) | 正样本 n | 召回率 | Wilson下界 | 放行率 | 耗时 p99 (ms) | 裁决 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `ALL` | 274626 | 160051 | 114575 | 218912 | 159593 | 0.00 | 34.71 | 140117 | 9.00 | 0.0225 | 766 | 93.1% (713/766) | 91.1% | 95.32% (261783/274626) | 1.48 | **FAIL** |
| `ex_hook` | 274626 | 160051 | 114575 | 218912 | 159593 | 0.00 | 34.71 | 140117 | 9.00 | 0.0225 | 766 | 93.1% (713/766) | 91.1% | 95.32% (261783/274626) | 1.48 | **FAIL** |
| `hooked` | 0 | 0 | 0 | 0 | 0 | N/A | N/A | 0 | N/A | N/A | 0 | N/A | N/A | N/A | N/A | **INSUFFICIENT_SAMPLES** |
| `v2/v2` | 398 | 0 | 398 | 0 | 0 | N/A | N/A | 0 | N/A | N/A | 0 | N/A | N/A | 100.00% (398/398) | N/A | **INSUFFICIENT_SAMPLES** |
| `v2/v3` | 39273 | 92 | 39181 | 19519 | 87 | 0.00 | 243.51 | 0 | N/A | N/A | 4 | 100.0% (4/4) | 51.0% | 99.87% (39220/39273) | 0.70 | **INSUFFICIENT_SAMPLES** |
| `v2/v4` | 6570 | 59 | 6511 | 3564 | 59 | 0.00 | 249.15 | 0 | N/A | N/A | 6 | 100.0% (6/6) | 61.0% | 99.47% (6535/6570) | 0.83 | **INSUFFICIENT_SAMPLES** |
| `v3/v2` | 37707 | 309 | 37398 | 9847 | 309 | 0.00 | 269.28 | 0 | N/A | N/A | 142 | 100.0% (142/142) | 97.4% | 99.67% (37582/37707) | 0.76 | **FAIL** |
| `v3/v3` | 63317 | 51495 | 11822 | 63066 | 51365 | 0.00 | 49.51 | 44555 | 10.80 | 0.0300 | 143 | 82.5% (118/143) | 75.5% | 94.00% (59521/63317) | 1.41 | **FAIL** |
| `v3/v4` | 61521 | 55379 | 6142 | 61351 | 55226 | 0.00 | 29.62 | 48465 | 9.01 | 0.0246 | 164 | 92.7% (152/164) | 87.6% | 92.01% (56608/61521) | 1.55 | **FAIL** |
| `v4/v2` | 5717 | 138 | 5579 | 1629 | 138 | 0.00 | 339.08 | 0 | N/A | N/A | 125 | 100.0% (125/125) | 97.0% | 98.93% (5656/5717) | 1.03 | **FAIL** |
| `v4/v3` | 46643 | 39532 | 7111 | 46485 | 39396 | 0.00 | 19.98 | 34883 | 5.95 | 0.0164 | 140 | 88.6% (124/140) | 82.2% | 93.39% (43559/46643) | 1.54 | **FAIL** |
| `v4/v4` | 13480 | 13047 | 433 | 13451 | 13013 | 0.00 | 31.72 | 12214 | 0.00 | 0.0000 | 42 | 100.0% (42/42) | 91.6% | 94.24% (12704/13480) | 1.11 | **FAIL** |

## 3. 本地无法估算原因分布 (全部审计行为分母)

| 原因码 | 出现次数 | 占比 |
|---|---|---|
| `OK` | 160051 | 58.28% |
| `UNSUPPORTED_V2_FACTORY:expensive:0xc802a440559cee8a66e2023403d34be9084a720e:FEE0_NOT_IN_V2_FEE_TABLE` | 31808 | 11.58% |
| `UNSUPPORTED_V2_FACTORY:cheap:0xc802a440559cee8a66e2023403d34be9084a720e:FEE0_NOT_IN_V2_FEE_TABLE` | 22550 | 8.21% |
| `NO_FEASIBLE_SIZE_FOUND:LEG1_MISSING_OR_ZERO_V2_RESERVES` | 21800 | 7.94% |
| `UNSUPPORTED_V3_VARIANT:expensive:0x16494a80e08bcb9285d87b67149d7b01774d82f8` | 9732 | 3.54% |
| `UNSUPPORTED_V3_VARIANT:cheap:0x16494a80e08bcb9285d87b67149d7b01774d82f8` | 9392 | 3.42% |
| `NO_FEASIBLE_SIZE_FOUND:LEG2_MISSING_OR_ZERO_V2_RESERVES` | 8954 | 3.26% |
| `UNSUPPORTED_V3_VARIANT:expensive:0xf03875b5ec5eac83cab83a6c2ab17844304aa7a0` | 2618 | 0.95% |
| `UNSUPPORTED_V3_VARIANT:cheap:0xf03875b5ec5eac83cab83a6c2ab17844304aa7a0` | 2429 | 0.88% |
| `NO_FEASIBLE_SIZE_FOUND:LEG1_STATE_RANGE_INCOMPLETE` | 1841 | 0.67% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:NO_LOCAL_TICK_WINDOW` | 731 | 0.27% |
| `UNSUPPORTED_V2_FACTORY:cheap:0xa95da9b9fcef09a07f99444fe9304457d6ecdcca:FEE0_NOT_IN_V2_FEE_TABLE` | 402 | 0.15% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:V4_SLOT0_EXTSLOAD_FAILED: RATE_LIMITED_LOCAL` | 301 | 0.11% |
| `ESTIMATE_EXCEPTION` | 282 | 0.10% |
| `MISSING_ETH_PRICE` | 218 | 0.08% |
| `UNSUPPORTED_V2_FACTORY:expensive:0xa95da9b9fcef09a07f99444fe9304457d6ecdcca:FEE0_NOT_IN_V2_FEE_TABLE` | 207 | 0.08% |
| `NO_FEASIBLE_SIZE_FOUND:LEG2_STATE_RANGE_INCOMPLETE` | 193 | 0.07% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:NO_LOCAL_TICK_WINDOW` | 192 | 0.07% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:TICKSPACING_CALL_FAILED: RATE_LIMITED_LOCAL` | 135 | 0.05% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:TICKSPACING_CALL_FAILED: RATE_LIMITED_LOCAL` | 107 | 0.04% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:V4_SLOT0_EXTSLOAD_FAILED: RATE_LIMITED_LOCAL` | 90 | 0.03% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:TICKSPACING_CALL_FAILED: MULTICALL_SUBCALL_FAILED` | 70 | 0.03% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:V4_TICKS_EXTSLOAD_FAILED: RATE_LIMITED_LOCAL` | 68 | 0.02% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:TICKS_CALL_FAILED: RATE_LIMITED_LOCAL` | 57 | 0.02% |
| `NO_FEASIBLE_SIZE_FOUND:LEG2_ITERATION_CAP_EXCEEDED` | 55 | 0.02% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:TICK_BITMAP_CALL_FAILED: RATE_LIMITED_LOCAL` | 53 | 0.02% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:V4_TICK_BITMAP_EXTSLOAD_FAILED: RATE_LIMITED_LOCAL` | 53 | 0.02% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:V4_TICK_BITMAP_EXTSLOAD_FAILED: RATE_LIMITED_LOCAL` | 53 | 0.02% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED` | 34 | 0.01% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED` | 34 | 0.01% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:TICKS_CALL_FAILED: RATE_LIMITED_LOCAL` | 25 | 0.01% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:V4_TICKS_EXTSLOAD_FAILED: RATE_LIMITED_LOCAL` | 25 | 0.01% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:TICKSPACING_CALL_FAILED: MULTICALL_SUBCALL_FAILED` | 15 | 0.01% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:TICK_BITMAP_CALL_FAILED: {'code': -32000, 'message': 'header not found'}` | 15 | 0.01% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:TICK_BITMAP_CALL_FAILED: RATE_LIMITED_LOCAL` | 14 | 0.01% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:TICKSPACING_CALL_FAILED: {'code': -32000, 'message': 'header not found'}` | 9 | 0.00% |
| `LOCAL_STATE_NOT_INITIALIZED:cheap:V4_SLOT0_EXTSLOAD_FAILED: {'code': -32000, 'message': 'header not found'}` | 6 | 0.00% |
| `UNSUPPORTED_V2_FACTORY:expensive:0xe0799417eff30a12249b8c30941bc2d7c52a0339:FEE0_NOT_IN_V2_FEE_TABLE` | 4 | 0.00% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:TICKSPACING_CALL_FAILED: {'code': -32000, 'message': 'header not found'}` | 2 | 0.00% |
| `LOCAL_STATE_NOT_INITIALIZED:expensive:V4_SLOT0_EXTSLOAD_FAILED: {'code': -32000, 'message': 'header not found'}` | 1 | 0.00% |

## 4. 丢弃候选层 (Drop candidates; R20-LQFIX)

原因码前缀 `UNSUPPORTED_V2_FACTORY` / `V4_HOOKS_NONZERO` / `UNSUPPORTED_V3_VARIANT` 的行是“确定不可交易”的丢弃候选；G6 放行率口径不变 (它们仍计放行)，此处单列，并给出若丢弃后的放行率。

| 分层 | 行数 | 丢弃候选行 | 明细 | 其中链上净利≥阈值 | 放行率(现口径) | 放行率(若丢弃候选) |
|---|---|---|---|---|---|---|
| `ALL` | 274626 | 79142 | UNSUPPORTED_V2_FACTORY=54971, UNSUPPORTED_V3_VARIANT=24171 | 53 | 95.32% | 66.51% |
| `ex_hook` | 274626 | 79142 | UNSUPPORTED_V2_FACTORY=54971, UNSUPPORTED_V3_VARIANT=24171 | 53 | 95.32% | 66.51% |
| `hooked` | 0 | 0 | - | 0 | N/A | N/A |
| `v2/v2` | 398 | 398 | UNSUPPORTED_V2_FACTORY=398 | 0 | 100.00% | 0.00% |
| `v2/v3` | 39273 | 21846 | UNSUPPORTED_V2_FACTORY=19699, UNSUPPORTED_V3_VARIANT=2147 | 0 | 99.87% | 44.24% |
| `v2/v4` | 6570 | 2998 | UNSUPPORTED_V2_FACTORY=2998 | 0 | 99.47% | 53.84% |
| `v3/v2` | 37707 | 28825 | UNSUPPORTED_V2_FACTORY=27793, UNSUPPORTED_V3_VARIANT=1032 | 0 | 99.67% | 23.22% |
| `v3/v3` | 63317 | 10954 | UNSUPPORTED_V3_VARIANT=10954 | 25 | 94.00% | 76.70% |
| `v3/v4` | 61521 | 5441 | UNSUPPORTED_V3_VARIANT=5441 | 12 | 92.01% | 83.17% |
| `v4/v2` | 5717 | 4083 | UNSUPPORTED_V2_FACTORY=4083 | 0 | 98.93% | 27.51% |
| `v4/v3` | 46643 | 4597 | UNSUPPORTED_V3_VARIANT=4597 | 16 | 93.39% | 83.53% |
| `v4/v4` | 13480 | 0 | - | 0 | 94.24% | 94.24% |

## 5. 召回去重口径与放行率若丢弃 (R20-LQ2)

G3 正样本 n 并列给出“按 (block, pool_cheap, pool_expensive) 去重”的口径 (一个 key 仅当其全部行都被放行才算召回)；**G6 判定口径 (R20-LPON-FIX)**: 丢弃候选 (含 `UNSUPPORTED_V3_VARIANT`) 判 drop 后的放行率 ≤ 8%；旧口径 (候选计放行) 作参考。

| 分层 | 正样本 n (行) | 召回 | 正样本 n (去重) | 召回 (去重) | Wilson下界 (去重) | 放行率(丢弃候选后, G6 判定) | G6 ≤8% | 旧口径放行率 | 旧口径 ≤8% (参考) |
|---|---|---|---|---|---|---|---|---|---|
| `ALL` | 766 | 93.1% (713/766) | 726 | 93.1% (676/726) | 91.0% | 66.51% | 否 | 95.32% | 否 |
| `ex_hook` | 766 | 93.1% (713/766) | 726 | 93.1% (676/726) | 91.0% | 66.51% | 否 | 95.32% | 否 |
| `hooked` | 0 | N/A | 0 | N/A | N/A | N/A | N/A | N/A | N/A |
| `v2/v2` | 0 | N/A | 0 | N/A | N/A | 0.00% | 是 | 100.00% | 否 |
| `v2/v3` | 4 | 100.0% (4/4) | 3 | 100.0% (3/3) | 43.9% | 44.24% | 否 | 99.87% | 否 |
| `v2/v4` | 6 | 100.0% (6/6) | 6 | 100.0% (6/6) | 61.0% | 53.84% | 否 | 99.47% | 否 |
| `v3/v2` | 142 | 100.0% (142/142) | 128 | 100.0% (128/128) | 97.1% | 23.22% | 否 | 99.67% | 否 |
| `v3/v3` | 143 | 82.5% (118/143) | 138 | 82.6% (114/138) | 75.4% | 76.70% | 否 | 94.00% | 否 |
| `v3/v4` | 164 | 92.7% (152/164) | 153 | 92.2% (141/153) | 86.8% | 83.17% | 否 | 92.01% | 否 |
| `v4/v2` | 125 | 100.0% (125/125) | 122 | 100.0% (122/122) | 97.0% | 27.51% | 否 | 98.93% | 否 |
| `v4/v3` | 140 | 88.6% (124/140) | 134 | 89.5% (120/134) | 83.2% | 83.53% | 否 | 93.39% | 否 |
| `v4/v4` | 42 | 100.0% (42/42) | 42 | 100.0% (42/42) | 91.6% | 94.24% | 否 | 94.24% | 否 |

## 6. 按池恒定偏差 (R20-LQ2；每腿本地/链上输出误差，口径=clean)

基准 `clean`: clean = 仅用两腿均无同块后续 swap 的行；all = 文件无该字段，用全部行。测得 471 个池，|中位数| > 1 bps 的池 27 个(leg1: L1/O1-1；leg2: (L2/O2)/(L1/O1)-1)。

| 池 | 行数 | 中位数 (bps) | std (bps) |
|---|---|---|---|
| `0x5a136cabe8ecf2c26ed77034831f02680dcc220ed30fc9d6c5dc044d67c0c8c7` | 1 | 386.32 | 0.00 |
| `0xbea39772e5c5c2730e56c014b2ef16185cc02d32` | 2 | -211.74 | 299.44 |
| `0x0edc3b054251fd1382d598e56162934e9c0355bb8bc6cd55eb6d0ee934fe6930` | 1 | 197.60 | 0.00 |
| `0xda363c3d99309666465f0832e55af1d1be31a932696ac9fcdd6324d1eb1cc0a6` | 3 | 37.18 | 28.50 |
| `0x4787de06472c7e3dced322d4f497091f5cedef81` | 17 | 36.39 | 38.09 |
| `0x585fc59131ec4b433bbddf0ccb635b862b1c8e9301e0c41bbb9bedf44b08a269` | 2 | 35.35 | 49.88 |
| `0x9af404c76308024aa18872ab3e9f7732a2001921` | 32 | 30.67 | 118.53 |
| `0x0ebd4650c9e641e9745b5a508a2d46935dfe753e` | 1 | 27.67 | 0.00 |
| `0xe9e93bd1fa0f05fcce035e0f4b456f7f8079e8da9a3dceefb0cc89607dfdaa6a` | 3 | 22.74 | 180.49 |
| `0x8e0915e4860ad0426dd2f740f44cf6f4f675ae8c9f6a0ad42e323aba809a6149` | 3 | 13.54 | 7.83 |
| `0x9dc7e0ebdcc074a114483c1ae898037aac8227b0` | 1 | 12.40 | 0.00 |
| `0x233b68e8e318e7cd74eca5cd3595e76da2746adf` | 1 | 7.00 | 0.00 |
| `0x1937215e6fa2f9f1cdd5192b623634be38af77cc` | 48 | 6.62 | 9.68 |
| `0x3fc401b25334a14afc1834851eb157fcaf9263b6` | 32 | -6.44 | 9.62 |
| `0xfc6676ca2252c28b487a8830bb1ac9078e6bb843` | 166 | 6.32 | 7.16 |
| `0x01eee4a5bf66cad762393a493fcf46ea9f5b0b92` | 89 | 4.38 | 12.54 |
| `0x153cd4cdaaa208c30cffa65a8ca168c72ea3f4df` | 445 | 3.51 | 9.77 |
| `0x5eaed561d88812a2d0ac4d1df65f9c793f7af316` | 23 | 3.30 | 4.76 |
| `0x2201331156e62457bae56ed6664aaae51276088b` | 107 | 3.00 | 6.17 |
| `0xa380d2e36e389884bc59c40d72cbdd250f28b052` | 2 | -2.05 | 2.55 |
| `0x2707cb88a6a40fa0f948f58958051ba097d6f6a3cf7f87929bd68ccc5becea24` | 2 | 1.87 | 2.65 |
| `0xc3747a2105d73f1ba9555570939cc18e8ef39ef9` | 49 | 1.60 | 6.45 |
| `0xae41c3cdacd271b9d152e4df07b7cf950dcdc17c` | 18 | 1.59 | 18.75 |
| `0xbb5da81e9b3cc4efc348438fdda61ea5c065d32b` | 11 | -1.48 | 27.01 |
| `0x0759985d218520b758d257d17c8b1e8050adf42c` | 4 | 1.43 | 0.89 |
| `0x9990de5a2eadfa50112077dae6630864d29ac309` | 280 | 1.05 | 17.29 |
| `0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269` | 1768 | 1.00 | 34.66 |

## 7. 窗口年龄分层的 Δgross 误差 (R20-LPON-FIX；基准=clean)

按两腿中较老的 tick 窗口年龄 (window_age_s) 分层；V2/V2 无窗口单列。clean = 仅用无同块后续 swap 的行。

| 窗口年龄 | 行数 | Δgross p50 (bps) | p99 (bps) | max (bps) |
|---|---|---|---|---|
| <60s | 1170 | 0.00 | 7.75 | 416.70 |
| 60-300s | 8101 | 0.00 | 10.63 | 534.15 |
| >300s | 130846 | 0.00 | 9.00 | 2968.69 |
| no_window | 0 | N/A | N/A | N/A |

