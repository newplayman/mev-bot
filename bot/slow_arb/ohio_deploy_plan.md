# Ohio 独立研究目录部署与 12 小时运行方案（L2 Slow Arb 影子模式返工版）

> **状态**：完全离线准备就绪，提交父代理验收。线上 12h 运行已由父代理授权，执行证据记录于 T001/l2-REPORT.md。未改动任何系统服务，未改动任何系统/cron，未连接任何非授权节点（严禁连接 18.191.158.48），零触碰 `~/rh`。

---

## 1. 部署原则与安全边界（硬红线）

1. **宿主机与目录隔离**：
   - 目标机器：AWS Ohio (`ubuntu@3.18.104.246`，us-east-2)。
   - **包层级完整性（严禁 flatten 平铺）**：
     远端部署必须完整保留 Python 包层级结构 `/home/ubuntu/ohio_research/bot/slow_arb/`，执行入口为 `python3 -m bot.slow_arb.runner`，杜绝任何将文件平铺到单一目录导致的 `ModuleNotFoundError: No module named 'bot'` 失败。
   - **严禁触碰 `~/rh`**：Ohio 原旧实盘目录 `~/rh` 下存有 `MIGRATED_TO_NODE` 守卫与 `LIVE_STOP`，本程序绝不进入该目录、绝不读取该目录文件、绝不修改或删除任何守卫。
   - **禁止连接违规节点**：严禁连接被封禁节点 `18.191.158.48`。
2. **系统零侵入**：
   - 不修改 `/etc/systemd/system/`，不创建任何系统级常驻 service。
   - 不修改系统 `crontab`。
   - 不修改网络代理、iptables 防火墙或内核参数。
3. **资金与操作零风险（只读影子）**：
   - 代码中无任何签名器接口、无任何私钥加载逻辑、无 `eth_sendRawTransaction` 调用。
   - RPC 方法严格受限在只读白名单 `{"eth_getBlockByNumber", "eth_gasPrice", "eth_call"}`，任何写操作在传输层直接抛出安全异常拦截。每个 quote 以 EIP-1898 blockHash 关联输入块 number/hash/timestamp，并保留请求/返回时间、响应摘要或错误。
   - 本地 `FakeRpcTransport` 具备严格 EVM selector 校验，拒绝任何非合约 ABI selector（防止未知 selector 绕过）。

---

## 2. 12 小时运行容量、限流配额与安全保护闸

### 2.1 硬截止时间与磁盘/日志双门限闸（保留归档，绝不删除）
- **时间硬截止**：设置 `--duration-seconds 43200`（12 小时整）。进程内部基于单调时钟轮询，超时自动优雅退出，无需依赖系统 cron 或人工 kill。
- **日志体积上限闸**：`--max-log-bytes 268435456`（256 MiB）。`shadow_observations.jsonl` 文件达到 256MiB 时，自动熔断停止追加，保留已有日志文件并归档，**严禁执行任何文件删除**。
- **磁盘剩余空间闸**：`--min-disk-avail-mb 500`。每轮通过 `shutil.disk_usage` 检测输出盘符可用空间，低于 500MB 时立刻触发熔断并停止写盘。

### 2.2 RPC 请求配额与共享协调（影子研究上限 0.2 rps 无突发，总父配额 ≤ 2.0 rps）
- **官方 Public RPC**：`https://rpc.mainnet.chain.robinhood.com`（ChainID 4663）。
- **共享单例限流器**：Transport、Poller 与 Heartbeat 强绑定同一个 `RpcRateLimiter` 实例，心跳指标 100% 真实反映 RPC 请求与退避现状。
- **部署配额 0.2 rps（无突发）**：严格漏桶间隔 `min_interval = 5s`，L1 优先使用其预算；L2影子单独最多 0.2 rps，合并总请求严格 `<= 2.0 rps`。每轮先取 latest block 元数据、eth_gasPrice，再串行 quote；路径采样稀疏必须按真实采样数与延迟报告，漏采不记成零机会。
- **429 退避策略**：
  - 单一入口计数，消除 429 双记 Bug。
  - 指数退避（1s → 2s → 4s → 8s → 最大 16s），连续多次 429 记录在 `heartbeat.json` 的 `rate_limiter_stats` 中。

---

## 3. 部署文件包与目录结构

远端部署目录严格维持标准 package 架构：
```text
/home/ubuntu/ohio_research/
├── bot/
│   ├── __init__.py
│   └── slow_arb/
│       ├── __init__.py
│       ├── UniversalOpportunityQuoter.bin-runtime   # 预编译 state override 字节码 (SHA: 2828da95...)
│       ├── whitelist.json                           # 37 REAL 机会白名单 (含源数据哈希清单)
│       ├── quoter.py                                # 动态 Keccak selector、gross/native/model 分列；模型净值不入 eligible
│       ├── rate_limiter.py                          # 默认 0.2 rps 零突发严格限流器
│       ├── attribution.py                           # 严格 UNKNOWN 归因与缺块/重复块追踪
│       ├── shadow_poller.py                         # 只读心跳与双门限保护驱动
│       └── runner.py                                # CLI 入口 (支持 --no-offline, --duration-seconds)
└── data/                                            # 运行产物目录 (保留上限 256MiB)
    ├── heartbeat.json                               # 实时心跳
    └── shadow_observations.jsonl                    # 机会日志
```

---

## 4. 部署与只读冒烟命令（仅限父代理明确授权的独立研究目录）

远端命令仅可在父代理明确授权的独立研究目录与窗口执行；不得访问生产目录或运行写 RPC。

### 4.1 目录初始化与代码同步（本地执行，保持 package 层级）
```bash
# 零触碰 ~/rh，传输至独立研究目录并保持 bot/slow_arb 层级
ssh -i ~/.ssh/aws-rh.pem ubuntu@3.18.104.246 "mkdir -p /home/ubuntu/ohio_research/bot/slow_arb /home/ubuntu/ohio_research/data"
scp -i ~/.ssh/aws-rh.pem bot/__init__.py ubuntu@3.18.104.246:/home/ubuntu/ohio_research/bot/
scp -i ~/.ssh/aws-rh.pem bot/slow_arb/* ubuntu@3.18.104.246:/home/ubuntu/ohio_research/bot/slow_arb/
```

### 4.2 远端 1 轮只读冒烟校验（Ohio 上执行，请求数 = 3 次：块元数据、gasPrice、单路径 eth_call）
```bash
cd /home/ubuntu/ohio_research && python3 -m bot.slow_arb.runner \
  --no-offline \
  --rpc-url https://rpc.mainnet.chain.robinhood.com \
  --max-rps 0.2 \
  --max-loops 1 \
  --only-rank 15 \
  --output-dir /home/ubuntu/ohio_research/data
```
预期输出：`Exit code: 0`，`heartbeat.json` 写入，最多3次请求（`eth_getBlockByNumber` + `eth_gasPrice` + 一次 `eth_call`），无任何签名与写入。rank 15 的 whitelist 与代码 hash 需父代理先核验。

### 4.3 12 小时只读影子启动命令（独立研究目录，带硬截止与磁盘闸）
```bash
cd /home/ubuntu/ohio_research && nohup python3 -m bot.slow_arb.runner \
  --no-offline \
  --rpc-url https://rpc.mainnet.chain.robinhood.com \
  --max-rps 0.2 \
  --max-loops 0 \
  --duration-seconds 43200 \
  --max-log-bytes 268435456 \
  --min-disk-avail-mb 500 \
  --output-dir /home/ubuntu/ohio_research/data \
  > /home/ubuntu/ohio_research/run.log 2>&1 &
```

### 4.4 检查与停止命令
```bash
# 查看心跳与限流器统计
cat /home/ubuntu/ohio_research/data/heartbeat.json
# 优雅停止 (进程亦会在 43200s 到达后自动退出)
# 仅在核对精确 PID 与命令行后，对本次研究进程发送 TERM；禁止宽泛匹配停止进程
```


## 5. 成本与观察口径（LUNA 修复）

- `gross_profit_token` 是报价器给出的毛值；缺失 `eth_gasPrice` 时 native net 为 `UNKNOWN`。
- 当前 GasUsed 只有 `MODEL_GAS_USED_RANGE`，结合 eth_gasPrice 得到的数值只能显示为 native/model net 区间，不能变成 `eligible` 或统计净利。USDG/USD 与 ETH/USD 只能由显式 CLI 参数及来源标签注入；USDG $1 仅可作为明确模型假设。
- 报价年龄按本轮 input block timestamp 到 quote 返回时间计算；超过 180 秒不计新鲜样本。每条 quote 记录 block hash、时间戳、请求/返回时间、latency、响应 SHA256 或错误与其 SHA256。
- 线上 smoke 与研究部署均须具备父代理明确授权；实际结果、启动时间、PID 与证据摘要见 T001/l2-REPORT.md。
