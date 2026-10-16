[DONE] T411 PARTIAL

2026-10-16（Asia/Shanghai）。按用户限制在 AMD/d3-111 上完成离线重算；0 新 RPC、0 生产操作。任务 ROOT：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t411-minout-luna-20261016T082312Z/evidence-20261016T082312Z；AMDROOT：/data2/liq-t411-minout-luna-20261016T082312Z；本轮运行目录：run-20261016T082312Z-t411。

## 结论

- 原人口文件 SHA `af84f1af32ba2bd2a4cecec15d1b8da3687f522ae939bd7580a285efc6025`：7105 行、322 候选、320 MIN_OUT（320/322=99.3789%）。历史首批边界取原文件前 3029 行：153 候选、151 MIN_OUT（151/153=98.6928%）。
- 按有序 venue 序列分组；各比例分母均为该范围/布局的候选数。

| 布局 | 首批 MIN_OUT/候选 | 全窗 MIN_OUT/候选 |
|---|---:|---:|
| V2>V2>V2 | 1/1 | 1/1 |
| V2>V2>V2>V2 | 2/2 | 2/2 |
| V2>V3>V2>V2 | 1/1 | 1/1 |
| V3>V2>V2 | 108/108 | 249/249 |
| V3>V3>V2>V2 | 39/39 | 67/67 |
| V3>V3>V3>V3 | 0/2 | 0/2 |

- 三条 trace 块 89901027/89901083/89901213 均顶层 `UniswapV2: K` 回滚；共拆 10 个 CALL swap 腿，delegate 子帧单列，不双算。每腿 `settled=false`、`actual_out=null`；V3 仅记成功 swap 的 interim delta，无 localquote。
- c2ab 池向 EXEC 转出税币的 transfer 参数/EXEC 净增分别为：004 `1980962114233216927396 / 1921533250806220419575`；005 `1974095721254453476472 / 1914872849616819872178`；006 `500313403854531055168 / 485304001738895123513`。整数差量反算均为 300 bps，且 `withheld == gross*3//100`；都是回滚 trace 中的未结算观察。
- c2ab 三条 V2 localquote 由同 trace reserves、池余额增量和原路线 fee 字段复算；gross quote 与池 transfer 参数相等，EXEC interim 净收相对 quote 的绝对误差 n=3、p50/p90=3.0%，标记 SAMPLE_ONLY。末腿 K 失败仅保留 requested-out diagnostic 和 quote 差，actual_out 不填。
- 原 prefix 未记录每腿 localquote / 精确 min_out_leg；final discovery amount_out 是全路线值。旧 8 个样本中仅 3 个 raw request/response 可用，余 5 个未发现，未造数。V2 fee 取原行 fee 字段（30）并按冻结源 `v2_math` bps/10000 公式；factory/table 绑定不在 trace 输入中。

## 验证与产物

- AMD 同路径 6 项测试全通过，另有直接调用 `build_trace_leg` 的 delegate 去重测试 1 项通过；两次 rc 均为 0。覆盖回滚输出置空、税差翻转、delegate 不双算、n=1 DEGENERATE、源 hash/行/id 篡改拒绝、关键写盘失败不返回 PASS。
- 禁删/自动清理扫描复跑 rc=1（ripgrep 无匹配），stderr 空；初次扫描参数错误 rc=2 的命令输出也保留。
- 运行 stdout/stderr/rc、测试输出、输入/冻结源 SHA、结果 SHA 见 ROOT/cmdlogs 与 ROOT/amd-output/manifest.json。结果 `analysis_status=PARTIAL`，生成文件哈希复核 0 mismatch；ROOT 约 600 KiB。
- ROLE_CN.md 在 `ops/t2/cliq/` 缺失；遵循本会话用户给定硬线。旧源、旧 ROOT、v31d 均未改。
