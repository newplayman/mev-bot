# BSC 链上套利研究交接（2026-10-03）

分支 `claude/bsc-onchain-arbitrage-e4b563`，PR [newplayman/mev-bot#90](https://github.com/newplayman/mev-bot/pull/90)。研究已于 2026-10-03 从 Mac mini 全部迁到 U26D，Mac 上的研究数据已清除。

## 1. 文档
- [BSC_ONCHAIN_ARB_RESEARCH_20261003_CN.md](BSC_ONCHAIN_ARB_RESEARCH_20261003_CN.md)：主报告，包括怎么竞争、缺口清单、竞争区外的场景，以及路线与闸门 G0/G1。
- [BSC_LOW_LATENCY_AND_MEV_MECHANICS_20261003_CN.md](BSC_LOW_LATENCY_AND_MEV_MECHANICS_20261003_CN.md)：低延迟服务商、"速度 vs 贿赂"的机制、MEV 与三明治生态。

## 2. 工具状态

| 工具 | 状态 |
|---|---|
| `tools/bsc_block_census.py` | 已验收。批量窗口普查，含原始数据落盘与离线重放 |
| `tools/bsc_census_deepdive.py` | 已验收。零网络深挖：显式贿赂、venue、非闭环桶 |
| `tools/bsc_census_follow.py` + `tools/bsc_census_rollup.py` | **实验性**。测试 33 个全过。Mac 冒烟失败（6 分钟 31 块，落后 772 块，原因是 Mac 代理网络）。**U26D 冒烟通过**：2026-10-03 15:48–15:51Z，3 分钟处理 377 块，结束时落后 26 块（约 12 秒），4 个端点成功数 109/111/104/70，失败 0/0/0/12。长时间运行时落后是否会累积尚未验证 |

## 3. U26D 上的位置（`/home/u00/bsc_research/`）

| 路径 | 内容 |
|---|---|
| `mev-bot/` | 本分支的独立 clone，从 `~/mev-bot` 克隆，origin 为 GitHub SSH；`~/mev-bot` 本身未改动 |
| `artifacts/bsc_block_census/` | 全部普查原始数据与报告：`full_20261003b/`（1,996 块，主数据集）、smoke 系列、`follow_smoke`（Mac）、`follow_smoke_u26d/`、`pinned/`（定时任务用的固定拷贝，含 SHA256SUMS）、`worker_reports/` |
| `session_logs/20261003/` | 本会话的 worker spec、agy 日志、4 份 sonnet 子代理调研转录（`tasks/*.output`） |

## 4. 正在运行的东西

- **U26D 用户 crontab**：`0 */4 * * * .../bsc_block_census/run_periodic_census.u26d.sh`
  - 只读，只用 PublicNode 免费端点。
  - 每轮采最近 2,000 块，跑完后做深挖，输出在 `artifacts/bsc_block_census/periodic/<UTC>/`。
  - 过了 `STOP_AFTER=20261006T2330`（本地时间）后自动跳过；**到期后请从 crontab 删除这一行**。
  - 每轮原始数据约 170MB，18 轮约 3GB。
- Mac mini 的 crontab 已移除这项任务。
- 跟随模式 **未** 长期运行，待用户批准（见 §5）。

## 5. 待用户决定
1. 是否在 U26D 上长期运行 `bsc_census_follow.py`（3–7 天，nice 19，`--disk-quota-gb 5`，不改任何 systemd 服务）。若批准，可以替代每 4 小时的批量普查。
2. 是否花约 $480 做 3 天 BlockRazor 按天服务的区块到达延迟 A/B 实测。需要 builder 同可用区的临时机器，预算另计。
3. 闸门 G0 的阈值（主报告 §7）。

## 6. 已知事项
- U26D 磁盘剩约 48GB，BSC 前向采集每天新增约 3GB，需关注。
- PublicNode 免费端点只回溯约 5,000 块（约 1 小时）的回执。
- 两个独立修复已在其他会话里进行：`bsc_forward_analyze.py` 的 PancakeV3 费率单位 bug，以及 `test_cu_ledger_backfill` 的日期依赖。
- 普查判定的已知局限：看不到内部 BNB 转账（真实贿赂未测）；利润解包成原生 BNB 的套利会被漏判；未计价的长尾代币利润价值未知。
