[DONE] G008 五缺口复核通过；只读 12h 观测已启动，数据采集中

- 复核候选 HEAD `edf8a8b3c837065f8d8a6f14caa3c87ba201e7ab`，分支 `gen/g008-uniswapx` clean。
- 离线复跑：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider tests/test_gen_g008_route_quote_fill.py tests/test_gen_g008_uniswapx_collect.py tests/test_gen_rh_rpc_pool.py -q` → `77 passed in 25.33s`；`git diff --check` 通过。
- 多输出 obligation 按 token 合并、同输入 token 直接扣除；native ETH/WETH 按1:1 raw单位 route 比较，wrap成本 UNKNOWN。无真实多输出 raw 样例，合成用例覆盖。
- 公开资格需 API `open` 且 exclusiveFiller 为零或 pinned head 已达 decayStartBlock；同任务外置 raw 有零 filler/open 订单样例。
- API 总限速≤4rps/burst1，discovery≤1、known poll≤2；callback进入有界队列，独立 worker 做 quote/receipt；溢出/未drain显式 UNKNOWN。
- `eth_getBlockByNumber` 在 RPC allowlist；历史高度需 archive_state，latest需head_state；共享 endpoint pacer默认2rps、硬上限5rps并有429退避。
- Fill按成功 receipt、tx/block、canonical Reactor Fill orderHash、filler/swapper/nonce核验；费用、gas转换、net PnL缺证仍 UNKNOWN。
- 外置DATA根 `/Volumes/My Passport/Local-Migrations/onchain-research-data` 位于 `/Volumes/My Passport` 挂载盘，`readlink`为空（目录本身非软链接）；`df`剩余722Gi。
- 运行目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008/open_12h_20261009T1429Z`，启动 `2026-10-09T14:29:36Z`，截止 `2026-10-10T02:29:36Z`；独立run，不触碰旧raw。
- PID `43798`，命令含 `--duration-seconds 43200 --deadline-utc 2026-10-10T02:29:36Z --quote-fill-hook --max-gap-seconds 10`；未启用 Alchemy fallback；日志、TMPDIR、raw均在外置盘。
- 首 checkpoint `2026-10-09T14:29:42.921Z`：2 polls、2 HTTP200、0×429、0 errors、50 orders、valid coverage 2.584s；首raw SHA256 `8f6ff5fe81fabcda833d7ae322f1d9010def532e50069a8932ad739079f793d7`。
- 前三响应均为同一50个已filled orders；queue已有50 PENDING/3 RUNNING/2 DONE，fills ledger增长，quotes尚未写入。持续观察是否出现 open 样例；HTTP成功覆盖不等于公开竞争样本。
- 既有 DATA ledger 有跨既往probe重复记录；新run目录隔离，单collector运行。代码去重作用域是当前进程，不承诺跨进程幂等。
- 当前仅报告启动与初始状态；需累计有效覆盖≥12h才可报完成。超时/间隙/429按checkpoint扣除；不足12h按有界补采并回报，不无限重启。
