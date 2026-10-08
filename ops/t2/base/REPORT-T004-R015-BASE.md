[BLOCKED] T-004-R015-BASE：Base 30 日历史 `Liquidate` 覆盖被公共端点 403/429 阻断，保留已验证部分样本。
已按官方 Morpho Blue Base 部署地址查询；精确 30 日区间为 51059867–52355867（2026-09-08T23:11:21Z 至 2026-10-08T23:11:21Z）。
已有连续成功日志覆盖 52345896–52355777，共 9,882 块；只观察到 3 条日志、1 笔交易、3 个 borrower、1 个 market。
历史窗口起点的三次 PublicNode logs 请求返回 HTTP 403，`base_public` 对同窗返回 HTTP 429；按三次连续失败规则停止，未用 Alchemy 或 Blockscout PRO 替代。
结论仅为覆盖受限；不能据此估算 30 日清算分布或净利润，后续以可用历史源/端点恢复后续扫为准。

## 地址与过滤条件

本次目标为 Morpho Blue Base 合约 `0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb`，事件为官方 `Liquidate` topic0 `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`。Morpho 官方部署地址见 [Morpho Blue contract addresses](https://docs.morpho.org/developers/contracts/addresses/)。请求均经本线 `RpcPool` 和共享 ledger；没有签名、交易、付费接口或密钥使用。

## 执行结果

30 日冻结窗口由公共 Base header 时间二分确定：起点块 51059867 的时间为 `2026-09-08T23:11:21Z`，前一块时间为 `2026-09-08T23:11:19Z`；冻结末端块 52355867 时间为 `2026-10-08T23:11:21Z`。边界请求 ID：起点 `037dd7e7d5d14829b3625dcd42300813`、前一块 `b39559b903204b30abfebb2feb103adb`、末端 `988f222a1f6644158c31fa1b47a1fff7`。

在历史起点按 5,000 块分段，PublicNode 三段均为 HTTP 403：

| 区间 | 结果 | Request ID |
|---|---|---|
| 51059867–51064866 | HTTP 403 | `795bf350ebd246d188eadf7a0d533e4a` |
| 51064867–51069866 | HTTP 403 | `a88d0e7475e94b118b830c19b97755cb` |
| 51069867–51074866 | HTTP 403 | `3ab263b2a6624e0abcf0098618c6b13c` |

相同首段通过另一个公共端点 `base_public` 只试一次，返回 HTTP 429，Request ID `1fee201f82db4680b03558bacd2da176`。扫描 checkpoint 显示 `planned_segments=260`、`completed_segments=3`、`stop_reason=three_consecutive_pool_failures`、失败段原始日志字节 `0`。公共端点近头能力探测的 500、1,000、2,000、5,000 块查询各成功并返回空数组（分别为 0 条），Request ID 依次为 `0348954fca6b43239c3fda7e6f37b493`、`47ed80591fcc423e872bb659d0080ee8`、`e07f262caa9b4b41975dcf60650fdfd9`、`2b0ddb64df6846139abeeb3fc6034e9e`。其中 2,000 与 5,000 块使用仅本次 probe 的本地跨度放宽；这只能说明近头单次响应成功，不能证明历史区间能力或归档能力。

扫描脚本 checkpoint 的实际输出摘要为 `planned=260, completed=3, completed_through_block=51074866, next_block=51074867, stop_reason=three_consecutive_pool_failures, eth_getlogs_call_invocations=3, raw_bytes=0`。失败 request IDs 和 HTTP 分类由同一 canonical ledger 记录；header、健康检查及并行任务也会产生事件，故不把本报告的 logs 请求量冒充共享 ledger 总量。

## 可复核的既有覆盖

外置合并摘要 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/BASE-r015/meta/coverage_union.json` 合并了既有成功 seed 窗口 52345896–52346895、41 次历史轮询覆盖 52346526–52353758、以及 4 个近头跨度探测的覆盖。连续并集为 52345896–52355777，共 9,882 块，占本次 30 日目标 1,296,001 块的约 0.76%；这不是全窗口扫描。观察窗口从 `2026-10-08T18:12:27.880618Z` 延伸到最后一次成功 logs probe `2026-10-08T23:08:30.562947Z`。

既有 1,000 块 seed raw `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/raw/recent_1000_logs.json` 含 3 条唯一日志，均在块 52346290、交易 `0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1`，同一 market ID `0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda`，涉及 3 个 borrower。41 次历史轮询均返回 0 条新日志；并集区间为 52346526–52353758。事件解码、偿还/抵押金额与净利分析由 T-004 主分析线继续处理，本覆盖探测不代替该分析。

外置证据目录：

- `.../T-004/BASE-r015/meta/window_boundaries.json`：30 日时间边界及 header request IDs。
- `.../T-004/BASE-r015/meta/span_probe.json`：近头跨度探测 raw 路径、span、结果数与 request/attempt IDs。
- `.../T-004/BASE-r015/meta/segments.jsonl` 与 `checkpoint/base_30d_scan.json`：失败历史段及停止 checkpoint。
- `.../T-004/BASE-r015/meta/coverage_union.json`：已有成功覆盖并集与事件去重统计。

## 代码与验证

`research/base/scan_morpho_r015_base.py` 是经 `RpcPool` 执行、raw-first 写盘并按三次连续失败停止的有界扫描器；`research/base/public_rpc_capability_manifest.json` 记录近头跨度样本及历史端点失败。历史大扫未成功恢复，因此本次没有启用 Alchemy 替代扫描。

实际验证命令输出：

```text
checkpoint {'planned_segments': 260, 'completed_segments': 3, 'completed_through_block': 51074866, 'next_block': 51074867, 'stop_reason': 'three_consecutive_pool_failures', 'eth_getlogs_call_invocations': 3, 'raw_bytes': 0}
poll_rows 41
poll_ranges 52346526 52353758
git diff --check: passed
AST_OK research/base/scan_morpho_r015_base.py
```
