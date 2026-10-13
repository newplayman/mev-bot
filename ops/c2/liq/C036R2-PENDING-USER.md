> **状态更新 05:1xZ：已解决**——用户 04:20Z 手动续跑（PID 676342，3 并发，日志 scan_resume.log）。本文件下面的命令不再需要执行，只保留作记录。

# C036-R2 待用户放行（c2-liq，2026-10-13T02:0xZ）

## 为什么需要你
- amd-mi50 上的扫描器 PID 3519644（`c036r2_scan.py`）从 00:50Z 起没有新进度，停在 345/1131 段。原因：单次 getLogs 查 5000 块，节点负载下约 16 s；客户端 25 s 超时后拆小重试，被放弃的查询仍在节点上跑，越积越多（节点 load 14）。
- 已扫：64.4–66.4M、82.18–87.07M；缺 66.4–82.18M（790 段）。
- c2 已原地改好脚本（备份 `c036r2_scan.py.orig-0155Z`）：单次查询 2000 块、超时 90 s、读入时去重。正在跑的进程用的仍是旧代码。
- c2 在 01:5xZ 尝试停进程并续跑，被 auto 分类器拒绝（理由是干扰在跑的作业）；之后连只读 ssh 也被拒。一级不代做。**R-046 终判暂维持"爆发频率 UNKNOWN（样本 1 次）"**。

## 命令（在 Mac 上逐段执行，或回复"批准 C036R2 续跑"由 c2 执行）

```bash
# 0) 只读确认：仍卡住（进度文件 mtime 停在 00:50Z 左右）
ssh d3-111-claude 'ps -o pid,etime,time -p 3519644; cd ~/mev-research/liq/c036r2 && stat -c "%y %n" scan_progress.json candidate_txs_cache.jsonl'

# 1) 停掉卡死的扫描器，备份断点
ssh d3-111-claude 'kill 3519644; sleep 3; kill -0 3519644 2>/dev/null && echo STILL_ALIVE || echo KILLED; cd ~/mev-research/liq/c036r2 && cp -p scan_progress.json scan_progress.json.bak-resume'

# 2) 断点续跑（3 并发、nice 10、日志写文件）
ssh d3-111-claude 'cd ~/mev-research/liq/c036r2 && setsid nohup nice -n 10 python3 -u c036r2_scan.py --rpc http://127.0.0.1:8547 --pairs-csv ~/mev-research/liq/c036r2/pairs.csv --out-dir ~/mev-research/liq/c036r2 --workers 3 --start-block 64400000 --end-block 87066473 > scan_resume.log 2>&1 < /dev/null & sleep 20; pgrep -f "c036r2_scan.py --rpc"; tail -5 scan_resume.log'
```

- 第 2 步启动后，日志应出现 `Resuming from checkpoint: 345 chunks` 和 `[3/5] Scanning 786 / 1131 chunks`（未扫段约 786–790）。之后每 5 段打印一次进度。
- 预计约 3 h（降速后的实际速率未实测）。跑完会自动写 `bursts.csv`、`REPORT-C036R2.md`、`receipts_cache.json`。
- 资源：单进程约 1.8 GB，满足 ≤4 GB 且 nice 10；只读本地家庭节点 RPC，不碰 feed / key2，零成本。
- 节点检查：续跑前确认 `eth_syncing=false`，最新块距今 ≤10 s（01:5xZ 时 syncing=false）。

## 续跑后 c2 做什么（需要能 ssh d3-111-claude）
1. 把 `bursts.csv`、`REPORT-C036R2.md`、`receipts_cache.json` 拷到 `codex-t2/c2liq/c036r2/`。
2. 验收：必须复现 10/12 那次 NVDAx3L 事件（约 $25.2k）；上链核对 3 笔大额是否闭环；按实际扫描天数折算月频率；排除经聚合器 0x6e2a35a7… 的单向兑换。
3. 把月频率和年期望并入 R-046 终判的 C036 一节，报一级。

## 若不放行
- 3519644 留在原处，继续空耗节点。R-046 维持"频率 UNKNOWN"，由影子盯盘实测频率代替。
