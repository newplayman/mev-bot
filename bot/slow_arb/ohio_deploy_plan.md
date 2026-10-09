# Ohio 独立研究目录部署与 48 小时运行方案（L2 Slow Arb 影子模式）

> **状态**：离线准备就绪，提交父代理验收。未在远端启动任何服务，未改动任何系统/cron，未连接任何非授权节点。

---

## 1. 部署原则与安全边界（硬红线）

1. **宿主机与目录隔离**：
   - 目标机器：AWS Ohio (`ubuntu@3.18.104.246`，us-east-2)。
   - **独立根目录**：使用全新隔离目录 `/home/ubuntu/ohio_research/slow_arb/`。
   - **严禁触碰 `~/rh`**：Ohio 原旧实盘目录 `~/rh` 下存有 `MIGRATED_TO_NODE` 守卫与 `LIVE_STOP`，本程序绝不进入该目录、绝不读取该目录文件、绝不修改或删除任何守卫。
   - **禁止连接违规节点**：严禁连接被封禁节点 `18.191.158.48`。
2. **系统零侵入**：
   - 不修改 `/etc/systemd/system/`，不创建任何系统级常驻 service。
   - 不修改系统 `crontab`。
   - 不修改网络代理、iptables 防火墙或内核参数。
3. **资金与操作零风险（只读影子）**：
   - 代码中无任何签名器接口、无任何私钥加载逻辑、无 `eth_sendRawTransaction` 调用。
   - 仅发起 `eth_call`（基于 state override 注入临时字节码）和 `eth_blockNumber` 查询。

---

## 2. 48 小时运行容量与磁盘保留上限

### 2.1 磁盘空间评估与 500MB 上限
- **Ohio 现状**：远端根卷剩余空间约 15 GB。
- **保留配额**：本研究进程分配上限为 **500 MB**，绝不挤占磁盘。
- **产物测算**：
  - `heartbeat.json`：固定单文件覆盖写，约 500 B。
  - `shadow_observations.jsonl`：仅在发现正净利机会或归因更新时写入，预计 48h 记录约 10,000–30,000 条，每条 ~250 B，总体积约 5–10 MB。
  - `run.log`（stdout/stderr 轮询汇总）：每 10 秒输出一行心跳汇总，48h 产生约 17,280 行，体积约 2.5 MB。
- **保护守卫**：
  - 启动脚本内置配额检查：若 `/home/ubuntu/ohio_research/slow_arb/` 整体体积达到 450 MB，自动触发告警并停止进一步落盘，转为内存丢弃。

### 2.2 RPC 请求预算与共享协调（≤ 2.0 rps）
- **官方 Public RPC**：`https://rpc.mainnet.chain.robinhood.com`（ChainID 4663）。
- **共享配额分配**：
  - L1 预测器（wsNET 清算）为最高优先级，分配 ≥ 1.0 rps。
  - L2 慢套利影子分配上限为 **1.0 rps**（甚至可配置为 0.5 rps）。
  - **两进程合计严格保证 ≤ 2.0 rps**，符合官方防封禁护栏。
- **48 小时请求总量预测**：
  - 以 1.0 rps 满负荷算：48h = 172,800 秒，总请求上限 172,800 次。
  - 若每轮轮询以 1 秒间隔抽样 1 个白名单池对，48h 请求量约为 172,800 次 `eth_call`。
- **429 退避策略**：
  - 遇到 429 时，执行指数退避（1s → 2s → 4s → 8s → 最大 16s）。
  - 连续 5 次 429 时，进入 60 秒冷却休眠，并在 `heartbeat.json` 中标记退避事件。

---

## 3. 部署文件包与目录结构

部署目录仅包含以下离线文件：
```text
/home/ubuntu/ohio_research/slow_arb/
├── UniversalOpportunityQuoter.bin-runtime   # 预编译 state override 字节码 (15,124 B, SHA: 2828da95...)
├── whitelist.json                           # 37 个 REAL 机会白名单 (SHA: 41128a6e...)
├── __init__.py
├── quoter.py                                # 只读 state-override eth_call 编码器
├── rate_limiter.py                          # 1.0 rps 速率与 429 退避控制器
├── attribution.py                           # 机会消失归因器 (TAKEN_BY_OTHER / EXPIRED / UNKNOWN)
├── shadow_poller.py                         # 只读心跳与轮询驱动
├── runner.py                                # CLI 入口
└── data/                                    # 运行产物目录 (保留上限 500MB)
    ├── heartbeat.json                       # 实时心跳
    └── shadow_observations.jsonl            # 机会日志
```

---

## 4. 待用户/父代理执行命令（已过零发送彩排）

所有命令待父代理统一裁决及用户授权，不在此子任务内自行发起：

### 4.1 目录初始化与代码同步（本地执行）
```bash
# 零触碰 ~/rh，仅传输到独立研究目录
ssh -i ~/.ssh/aws-rh.pem ubuntu@3.18.104.246 "mkdir -p /home/ubuntu/ohio_research/slow_arb/data"
scp -i ~/.ssh/aws-rh.pem -r \
  bot/slow_arb/{__init__.py,quoter.py,rate_limiter.py,attribution.py,shadow_poller.py,runner.py,whitelist.json,UniversalOpportunityQuoter.bin-runtime} \
  ubuntu@3.18.104.246:/home/ubuntu/ohio_research/slow_arb/
```

### 4.2 远端 1 轮只读冒烟校验（Ohio 上执行，请求数 ≤ 2 次）
```bash
python3 /home/ubuntu/ohio_research/slow_arb/runner.py \
  --rpc-url https://rpc.mainnet.chain.robinhood.com \
  --max-rps 1.0 \
  --max-loops 1 \
  --output-dir /home/ubuntu/ohio_research/slow_arb/data
```
预期输出：`Exit code: 0`，`heartbeat.json` 写入，总请求数 2 次（1 次 `eth_blockNumber` + 1 次 `eth_call`），无任何签名与写入。

### 4.3 48 小时只读影子启动命令（用户执行）
```bash
nohup python3 /home/ubuntu/ohio_research/slow_arb/runner.py \
  --rpc-url https://rpc.mainnet.chain.robinhood.com \
  --max-rps 1.0 \
  --max-loops 0 \
  --output-dir /home/ubuntu/ohio_research/slow_arb/data \
  > /home/ubuntu/ohio_research/slow_arb/run.log 2>&1 &
```

### 4.4 检查与停止命令
```bash
# 查看心跳
cat /home/ubuntu/ohio_research/slow_arb/data/heartbeat.json
# 优雅停止
kill $(pgrep -f "ohio_research/slow_arb/runner.py")
```
