# Provenance of pb_raw_sample Test Fixtures

## 1. 概述与夹具来源

本目录下的夹具文件严格从原始样本目录 `raw_sample/` 原样逐字节保留截取，未经任何编造、篡改或格式重排。

所有行均保留原始请求时间戳、端点、状态码、哈希与原始载荷数据，用于支持离线配对与时间偏差丢弃测试（`tools/test_pb_analyze.py`），消除测试对宿主机外部路径的硬编码依赖。

## 2. 夹具文件来源清单

| 夹具文件相对路径 | 原始文件来源路径 | 截取行号 | 行数 | 文件大小 (Bytes) | SHA-256 哈希值 |
|---|---|---|---|---|---|
| `hyperliquid/2026-09-24/sample.jsonl` | `raw_sample/hyperliquid/2026-09-24/sample.jsonl` | 1-4（全量保留） | 4 | 244,148 | `03a0b1d0effb7590d84f03cd244963aa3e914dcdf9ffb3f3f897e1ee5045ab95` |
| `lighter/2026-09-24/lighter_snapshot.jsonl` | `raw_sample/lighter/2026-09-24/lighter_snapshot.jsonl` | 1-2（全量保留） | 2 | 917,920 | `e38621bf47d8477cd18ce47caa31ea2afe1e684d64019f376a993a9ec01d40e5` |

## 3. 行内容明细与最小必要性证明

### 3.1 Hyperliquid 样本行 (`sample.jsonl`)
- **行 1** (60,980 字节): `timestamp = 2026-09-24T00:00:16.451228+00:00`，与 Lighter 行 1 配对（时间差 10.16s，12 个标的 `JOINED_OK`）。
- **行 2** (61,013 字节): `timestamp = 2026-09-24T00:01:29.929470+00:00`，与 Lighter 行 2 配对（时间差 10.16s，12 个标的 `JOINED_OK`）。
- **行 3** (61,058 字节): `timestamp = 2026-09-24T00:02:43.050032+00:00`，无 Lighter 对应周期的快照，产生 1 条 `UNMATCHED_NO_COUNTERPART` 丢弃记录。
- **行 4** (61,093 字节): `timestamp = 2026-09-24T00:03:55.933669+00:00`，无 Lighter 对应周期的快照，产生第 2 条 `UNMATCHED_NO_COUNTERPART` 丢弃记录。

### 3.2 Lighter 样本行 (`lighter_snapshot.jsonl`)
- **行 1** (458,695 字节): `timestamp = 2026-09-24T00:00:26.614769+00:00`，包含全市场订单簿及资金费响应，与 HL 行 1 匹配。
- **行 2** (459,223 字节): `timestamp = 2026-09-24T00:01:40.091376+00:00`，包含全市场订单簿及资金费响应，与 HL 行 2 匹配。

### 3.3 截取行数与断言成立的数学必要性说明
- 为成立 `paired_count=2` 与 `JOINED_OK=24`（每个配对包含 12 个标的），必须包含至少 2 个匹配周期（HL 行 1、2 及 LI 行 1、2）。
- 为成立 `dropped_count=2`（`UNMATCHED_NO_COUNTERPART=2`），HL 侧必须多出 2 条无对手方的独立周期记录（HL 行 3、4）。
- 当 `max_skew_seconds=5.0s` 时，因两侧时间差约为 10.16s，2 个匹配周期均被判定为 `TIME_SKEW_EXCEEDED` 丢弃（2 条），加上 2 条 `UNMATCHED_NO_COUNTERPART`，严格复现 `dropped_count=4` 与 `paired_count=0`。
- 因此，HL 4 行与 LI 2 行（共 6 行）已是使既有全套测试断言完全成立的最少必要行集。
- 关于体积：Lighter 单条快照包含百余个市场的完整订单簿详情，单行原始字节即达 458KB；在遵守“禁止手工编造、必须逐字节保留真实所选行”的前提下，夹具总大小为 1.14 MB。
