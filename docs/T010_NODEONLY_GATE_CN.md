# T010: Node-Only 健康观察器与 18600 RPC Gate 运行包规格与交付

## 1. 任务背景与禁令遵从
在官方 Sequencer Feed 禁令生效背景下，除 Nitro 进程外任何研究工具均不得直连官方 Feed。本工具包提供了全套纯本地（Node-Only）健康观察与 18600 RPC Gate 机制，作为 T007 / T009 新运行窗口的共同前置运行包。

## 2. 核心源码组件 (tools/chain_census/)
1. **`nodeonly_rpc_gate.py`**:
   - 监听 `127.0.0.1:18600`，唯一允许的客户端研究 RPC 门禁。
   - 内部上游转发至 `http://127.0.0.1:8547`，禁止任何采集器绕门裸连 8547。
   - 白名单强制读方法、`eth_call`、区块头和 receipts。
   - 支持 fillsim 的只读 `debug_traceCall`（必须使用 `callTracer`，禁止任何 `stateOverrides`/`blockOverrides`，禁止非 0 `value`）。
   - 严格拦截任何发送（`eth_send*`）、签名、管理以及过滤器变更方法（`eth_newBlockFilter`, `eth_newFilter`, `eth_uninstallFilter`, `eth_getFilterChanges`）。
   - 当健康文件缺失、stale (>1.0s) 或报 unhealthy 时，或者 P4 标记文件存在，或者根分区使用率 >85% 时，立即闭门暂停转发（Fail-Closed）。

2. **`nodeonly_health_watch.py`**:
   - 严格仅连接 `ws://127.0.0.1:8548`，订阅 `newHeads`。
   - 彻底废除官方 Feed 连接逻辑；若输入官方域名直接异常拒绝。
   - 校验订阅 ack、header 格式与哈希、高度单调性与分叉 reorg。
   - 严格时钟新鲜度硬限：$\Delta t \le 1.0\text{s}$（不采用三级旧 3s 建议）。
   - 结合 `nodeonly_log_summary.py` 的 Nitro 只读日志状态（behind, backlog, lagging, error）。
   - `feed_relative_lag` 明确报告为 `None`，不伪报 0.0；模式标定为 `NODE_ONLY_WITH_LOG_GUARD`。
   - 样本退化（$n=0$）显式隔离并标记 `DEGENERATE_NO_OBSERVATIONS`。

3. **`nodeonly_log_summary.py`**:
   - 只读提取 Nitro 运行日志指标，输出原子 JSON 状态。
   - 检测 behind、backlog、source error 与根分区磁盘超标。
   - 绝不触碰生产 `~/rh` 或执行重启。

4. **`nodeonly_supervisor.py`**:
   - 有界 Owner 监督进程，统一在 `/data/census_work/<new_dir>` 下以 `nice -n 19` 调度三个子进程。
   - 独立硬截止：满足 T009 $\ge 3\text{h}$ 与 T007 $2\times \ge 60\text{min}$，硬截止上限 `2026-10-09T00:30Z` (Unix Epoch 1791505800)。
   - 启动前预检：P4 不存在、根分区空闲率 $>15\%$、18600 端口未被占用。feed 检查要求 `--feed-source-proof` 提供来源、UTC 时间、范围、既有只读命令与对应 `known_feed_ips`；空列表或不匹配时 fail-closed。
   - 只读执行 `ps -eo pid=,args=` 与 `ss -tanp`；已知 feed IP 的活动 socket 必须有 PID，且该 PID 在 ps 中的可执行文件 basename 精确为 `nitro`。必要时操作员可选 `--ss-use-sudo`，它只执行固定 argv `sudo -n ss -tanp`；默认仍是不带 sudo 的 `ss -tanp`。sudo 拒绝、命令失败、无法读取 PID/归属或发现其他进程时 fail-closed，不存在通用 sudo 命令入口，也不做 DNS/feed 探测。
   - 子脚本路径固定从包内 `tools/chain_census` 定位，和 `--work-dir` 分离；PYTHONPATH 包含解包根及显式依赖路径。
   - 真实就绪（Readiness）校验：观察器产出有效健康记录且 Gate 端口实际 TCP 连通（不单纯依赖 PID）。
   - P4 出现立即终止所有子进程，写 `P4_SEEN`，绝无自动 resume。
   - 退出时精确核路径清理进程树（SIGTERM -> 5s -> SIGKILL），生成 `gate_final.json`。

## 3. 节点 stage/start/status/stop 命令
以下命令供后续三级在授权环境中使用；本交付状态为准备，未在节点运行。

```bash
mkdir -p /data/census_work/<session_dir>
tar -xzf primary_nodeonly_gate_bundle.tar.gz -C /data/census_work/<session_dir>
mkdir -p /data/census_work/<session_dir>/vendor
tar -xzf /data/census_work/<session_dir>/websockets-15.0.1-purepy.tar.gz -C /data/census_work/<session_dir>/vendor
PYTHONPATH=/data/census_work/<session_dir>/vendor python3 -c "import websockets; assert websockets.__version__ == '15.0.1'; print(websockets.__version__, websockets.__file__)"
python3 /data/census_work/<session_dir>/tools/chain_census/nodeonly_supervisor.py \\
  --work-dir /data/census_work/<session_dir> \\
  --feed-source-proof /data/census_work/<session_dir>/feed_source_proof.json \\
  --purepy-deps /data/census_work/<session_dir>/vendor \\
  --docker-container <DISCOVERED_NITRO_CONTAINER> --duration-s 10800 --prep-margin-s 600
python3 -c "import json; from pathlib import Path; p=Path('/data/census_work/<session_dir>'); print(json.loads(p.joinpath('gate_readiness.json').read_text()))"
python3 /data/census_work/<session_dir>/tools/chain_census/nodeonly_stop.py \\
  --work-dir /data/census_work/<session_dir>
```

默认磁盘检查路径仍为 `/`；只允许隔离测试通过 `--disk-check-path` 显式更改。P4 标记保持只读，safe stop 只校验并终止该 work-dir 登记的 supervisor PID。

## 4. 测试与验证
如果操作员的只读 `ss -tanp` 无法显示系统 Nitro PID/归属，先在节点侧只读核验 `sudo -n ss -tanp` 输出；仅在该固定命令可执行且 socket 所有者可核验时，才在上方 start 命令增加 `--ss-use-sudo`。`tests/test_nodeonly_gate.py` 当前包含 24 项单元与集成测试，包括实际 tar 解包后的 supervisor 子进程启动、显式 `--purepy-deps`、固定 sudo argv/拒绝路径、fake WS/log/HTTP 环回服务、readiness、`eth_call` 转发、精确 PID safe stop 与本地 P4 停机。测试只连接 127.0.0.1，所有 fixture 保留。
