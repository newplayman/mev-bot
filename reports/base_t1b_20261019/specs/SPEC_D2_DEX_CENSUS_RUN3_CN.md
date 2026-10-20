> **第 3 次执行说明（一级，2026-10-19T20:1xZ）**：上一轮（run2）的代码与 U26D 远端目录 `/home/u00/mev-research/base/t1b_next_d2_20261019/` 已存在，窗口 `20261015_02` 已跑完（或接近跑完）。一级已停掉上一轮的远端驱动进程。本轮在已有文件基础上继续，**不要从零重写、不要删除任何已有文件或目录**。必须先做以下三处修改，再续跑：
> 1. **磁盘**：第 2 阶段仍可用 `eth_getBlockReceipts` 按块取回执，但**只把候选交易的回执写盘**（其余在内存里丢弃）；`raw/receipts.jsonl` 不再存整块回执。已跑完的 `20261015_02` 不重跑（它的 280 MB 原始文件保留，不删除）。目标：每个新窗口原始数据 <30 MB。
> 2. **顺序**：先跑平静日 `2026-10-18` 的 6 个窗口，再跑 `2026-10-15` 剩余 5 个窗口。每个窗口完成即写 `result.json`，驱动脚本跳过已有 `result.json` 的窗口（断点续跑）。
> 3. **端点**：从池中去掉 `https://1rpc.io/base`（上一轮 723 次 rpc_error）。第 2 阶段（取回执）可额外使用支持 `eth_getBlockReceipts` 的免费公共端点分担负载——对 `https://base-mainnet.public.blastapi.io`、`https://base.drpc.org`、`https://base-rpc.publicnode.com`、`https://base.llamarpc.com` 各做**一次**探测，能用的加入第 2 阶段池；每端点仍 ≤3 请求/秒，403/CF 永久剔除。第 1 阶段（无地址 getLogs）仍只用支持它的端点。
> 4. 远端驱动启动方式必须是 `ssh u26d 'cd <目录>; nohup python3 -u <驱动脚本> >> run_all.log 2>&1 < /dev/null &'`（注意用分号而非 `&&`，否则 ssh 会挂住），然后短轮询。
> 5. 先完成 a/b 并写出报告第一部分（12 个窗口；若时间不够，平静日 6 个窗口必须完整），再做 c/d。

# SPEC D2_DEX_CENSUS：Base DEX 原子套利分层普查（只读研究）

你是执行器。**直接执行到交付，不要只输出计划、不要等待审阅、不要询问是否继续。** 报告用简体中文；代码标识符英文。

## 长时间命令（硬性要求，前两轮因此丢过进度）
- **禁止使用你自己的"后台任务"功能**；任何单条命令不得超过 5 分钟。
- U26D 上的计算一律：`ssh u26d 'cd <远端目录> && nohup python3 -u <脚本> <参数> > <窗口>.log 2>&1 < /dev/null &'` 启动，然后用短的前台 `ssh u26d 'tail -5 …; pgrep -af "[p]ython3 -u <脚本名>"'` 每约 60–120 秒查一次，直到结束，再 `scp` 结果回来。多个窗口可串行排队（一个 nohup 驱动脚本依次跑），必须支持断点续跑（已完成窗口跳过）。

## GOAL
回答"Base 上 DEX 原子套利（循环 swap）的钱是不是被优先费拍卖 / Flashblocks 流吃光了，以及有没有在位者不碰的覆盖面缝隙"。10/9 的普查只有一个 15 分钟窗口（净 $32.99、42 个 bot / 111 EOA、头号 gross 17.5% / tx 20.8%），本任务把它补成分层样本。只做历史数据只读测量；不涉及任何发送、签名、部署或执行方案代码。

## CONTEXT（自包含）
- 起点工具（只读参考，**不要修改**）：本工作树 `reports/base_t1b_20261019/D2_DEX_CENSUS_agy/baseline_tool/`：
  - `evm_arb_census.py`（10/12 版，1,270 行：循环 swap 检测、净>0、倾销假阳性剔除、LP mint/burn/collect 可疑标记、V4 PoolManager 路径、按 `--from-block/--to-block` 运行）；
  - `rpc_pools.json`（含 Base 8453 端点；注明 publicnode / pocket / drpc 匿名端点拒绝无地址 `eth_getLogs`）；
  - `verify_tx.py`；`T2B_EVM_ARB_CENSUS_CN_20261009.md`（10/9 报告，§5 盲区必读：原生币腿不可见、以 ETH 留存利润的 bot 被判 WETH 净负、Base 的 XDP 倾销假阳性）。
  - 复制为 `d2_census.py` 再扩展；**同一检测器口径**（循环 swap、净>0、剔除倾销与 LP 假阳性、含 V4 PoolManager）。
- **RPC 文件**：从 `rpc_pools.json` 生成只含 Base `tier 0`（免费公共）端点的副本 `rpc_pools_tier0.json`，**删掉其中 tier 1（`base_drpc_key`，要 key）与 tier 2（Alchemy）条目**——即在副本里不出现，不是靠运行时跳过。
- 窗口（12 个，每个 1 小时）：UTC `02:00 / 06:00 / 10:00 / 14:00 / 18:00 / 22:00` 起各 1 小时，两天：`2026-10-15`（爆发日，当天有大规模清算波）与 `2026-10-18`（平静日）。块号由时间戳二分得到（Base 约 2 秒/块），写明每个窗口的起止块。**金额一律按平静日 / 爆发日分列；禁止用 30 天总额外推日收入**；日化时用"该日 6 个窗口合计 × 4"作上界估计并注明。
- Base 规则：Flashblocks 200 ms 子块、按优先费排序、无公共 mempool。

## 每个窗口要输出（交付 a/b）
- 候选数、循环数、gross / net（USD）、bot 合约数、EOA 数、头号 bot 的 gross 份额与 tx 份额；
- **优先费 / 毛利 比值分布**：每笔 `(effectiveGasPrice − baseFee(块)) × gasUsed`（换成 USD）÷ `gross_usd`，给中位 / p25 / p75；同时给总费（含 L1 数据费 `l1Fee`）÷ gross；
- **赢家与触发 swap 同块比例**：对每笔循环套利，找它所用池子上**最近一次非套利 swap**（来自非 bot 的 tx，位于该套利之前）；触发在同一块记 `same_block=true`，并记块内位置差；给同块比例；
- revert：若免费 Blockscout（如 `https://base.blockscout.com/api/v2/...`，不需 key）可用，取窗口内前 5 名 bot 合约的 status=0 笔数与 gas；不可用（402/需 key）标 UNKNOWN，不要找替代付费源。

## 发射窗口（交付 c）
- 最近 30 天（UTC `2026-09-20` 至 `2026-10-19`）的新池事件：Uniswap V2/V3 `PoolCreated`/`PairCreated`、Aerodrome V1 `PoolCreated`、Aerodrome Slipstream `PoolCreated`、Uniswap V4 PoolManager `Initialize`。工厂地址取官方文档并链上核验（`eth_getCode` 非空 + 窗口内确有事件）；以下仅为候选、**必须核验**：UniV3 factory `0x33128a8fC17869897dcE68Ed026d694621f6FDfD`、UniV2 factory `0x8909Dc15e40173Ff4699343b6eB8132c65e18eC6`、Aerodrome PoolFactory `0x420DD381b31aEf6683db6B902084cB0FFECe40Da`、Slipstream CLFactory `0x5e7BB104d84c7CB9B682AaC2F3d509f5F406809A`、V4 PoolManager `0x498581fF718922c3f8e6A244956aF099B2652b2b`。
- 选新池中创建后 6 h 内 swap 数最多的 50 个；统计创建后 0–6 h 内触及它们的循环套利笔数、在位者捕获净利，对比同池 24–30 h 的稳态；
- "窗口内无人捕获的价差"：新池与同代币对最深的其它池之间，价格偏离 >1% 且持续 ≥2 个连续采样点（每 30 块采一次）期间没有任何循环套利 tx 触及该新池——给样本（目标 ≥10 条，不足如实写），附块号、价差、两边深度。

## 覆盖面（交付 d）
- 在位者循环套利触及的 venue（合约/工厂）集合与各自占比；
- Aerodrome 长尾、Hanji、Tessera、ElfomoFi 等是否出现在赢家路线里（地址取官方文档或公开数据页，只读访问；查不到标 UNKNOWN）；
- "有持续价差但 30 天无套利 tx"的池（目标 ≥10 个，尽力而为），附价差与深度；做不了写明原因与缺什么数据。

## 判定（交付 e，写进报告）
- 同时满足【6 个平静日窗口中位净（在位者全体，trimmed，日化）≥ $1.5k/天、头号 tx 份额 <40%、同块比例 <60%、优先费/毛利中位 <50%】→ 标 `B+`；
- 同块比例 ≥80% 或优先费/毛利中位 ≥50% → 判"Flashblocks 流 / 优先费拍卖"，关闭 Base DEX 速度缝隙；
- 发射窗口或覆盖面任一有 ≥10 条无人捕获样本 → 单列 `WATCH` 并给出触发器定义；
- 其余情况如实写落在哪一档。

## RPC 与连接纪律（写进代码）
- 只用 `rpc_pools_tier0.json` 中的免费公共端点；每端点 ≤3 请求/秒；429/5xx 指数退避（30 s→10 min）；403 / Cloudflare 挑战 / 额度类报错 → 该端点本次永久剔除；`eth_getLogs` 分块并断点续跑；总预算 ≤250,000 次；显式 `User-Agent: mev-research-d2/1.0`；逐请求计数落 `rpc_log.jsonl`（时间、端点主机名、method、状态、耗时）。
- **不得**使用任何带 key 的端点或 API：不读 `~/.config/ats/secrets.env`、`~/.config/mev-research/base_rpc.env`，不用 ATS_ALCHEMY_*、dRPC key、付费 Blockscout。公开网页只读，不登录不注册。

## TARGET / CWD
- 代码与交付：本工作树 `reports/base_t1b_20261019/D2_DEX_CENSUS_agy/`（`baseline_tool/` 只读）。
- 计算在 U26D：远端目录 `/home/u00/mev-research/base/t1b_next_d2_20261019/`（已建，只新建）。先 `ssh u26d 'df -h ~'`；产物与原始缓存合计 <2 GB（把工具的 `--max-bytes` 设为 1.5 GB）。Python 3.14 标准库 + 已装库。

## CONSTRAINTS
- **只新建；禁止 `rm`、`rm -rf`、`git clean`、`git reset` 及任何删除操作（本地与远端）。**
- 不连 `18.188.1.151`（实盘机）、不连 Ohio 节点、不开 8548/9642、不连任何官方 feed；不读任何密钥；不签名、不发送、不部署；不重启任何 Base 进程。
- 不要 `git commit` / `git push`；不要修改 `reports/base_t1b_20261019/D2_DEX_CENSUS_agy/` 以外的文件。
- 先做 a/b（12 个窗口），写出报告第一部分；c/d 在其后。时间紧时 c/d 可 PARTIAL，但 a/b 必须完整。

## DELIVERABLES（`reports/base_t1b_20261019/D2_DEX_CENSUS_agy/`）
1. `d2_census.py`（及驱动脚本）、`test_d2_census.py`（离线单测：同块判定、优先费比值、日化口径、窗口块号计算；不联网）、`rpc_pools_tier0.json`。
2. 每窗口 `windows/<日>_<HH>/result.json`、`cyclic_txs.json`、`summary.md`。
3. `d2_windows_summary.json` 与 `REPORT_D2_DEX_CENSUS_CN.md`：表 a/b（12 窗口逐行 + 平静日 / 爆发日两组的中位与合计）、c、d、e 判定、抽查清单（10 笔循环套利 tx，平静 / 爆发各 5，附 tx_hash 与原始回执路径，供一级逐笔复核）、盲区（沿用 10/9 §5 并补充）、运行统计（请求数、各端点成功率、429/403 次数、耗时）。
4. `rpc_log.jsonl`、各窗口 `.log`。

## VALIDATION（交付前自己跑并贴输出）
- `python3 -m pytest -q test_d2_census.py` 全部通过。
- 用工具对 10/9 报告里已手验的 Base 样本 tx `0xd191187b7c88b3f61b12191464a3cde711e30d18b76e506954cfd38318c42e52` 复算，gross 应 ≈ $7.4963、net ≈ $5.26（写出差异）。
- 每窗口 `循环数 ≤ 候选数`；平静日 / 爆发日合计 = 各窗口之和。
- 报告末尾写 `TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL（原因）`。
