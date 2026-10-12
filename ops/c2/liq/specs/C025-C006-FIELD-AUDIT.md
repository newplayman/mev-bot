unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C025 C006 定时探针：逐层字段核对（只读静态分析 + 真实夹具离线跑，不发交易）

背景：C020 批 1 零触发，原因是真实事件缺一个代码需要的字段（calldata），代码静默跳过、不报警，而 E2E 测试用的手写假事件恰好带了这个字段。现在对 C006 定时探针做同类核对。

链路（每层列出：真实输出实际带哪些字段 / 下一层代码要求哪些字段 / 缺失项 / 缺失时的行为是"报警停机"还是"静默"）：
- L1 预测生成：`DATA/shadow_monitor.py`（AMD c108 影子监控，写 `predicted_times.jsonl`）。接口文档：`ops/c2/gen/C109_INTERFACE_CN.md`。真实夹具：`DATA/real_crossing_fixture_85816199.json`。
- L2 AMD→Mac 同步：`DATA/c108-sync.sh`（注意 rsync 的 `|| true` 会吞掉错误）。
- L3 Mac→新机镜像：`ops/c2/liq/timed_autofire/mirror_daemon.py`（配置示例 `mirror.example.json`）。
- L4 新机 watcher：`ops/c2/liq/timed_autofire/watcher.py`（以及 `supervisor.py`、`mac_event_bridge.py` 中涉及输入的部分）。
- L5 runner 定时路径：`DATA/r028_trigger_runner.py` 的 `validate_trigger` 中 timed 分支（约 191–210 行），要求 recv_monotonic_ns / block_target / ts_target / lead_ms / market / pred_id。
- 现场：`DATA/ohio_c006_listing.txt`（新机 c006 目录，目前**没有 predicted_times.jsonl**）、`DATA/amd_listing.txt`（AMD 上也没有 predicted_times.jsonl；按接口文档，首次预测前不生成该文件）。

任务：
1. 列出上述 5 层的字段契约表（file:line），逐个标出名称、类型或单位不一致的地方（例如 ts 是秒还是毫秒、block_target 允许 null、pred_id 由谁生成、recv_monotonic_ns 由哪一层补）。
2. **用真实夹具跑一遍**：若 `shadow_monitor.py` 有可离线调用的预测或导出函数，把 `real_crossing_fixture_85816199.json` 喂进去，生成一行真实结构的 predicted_times 行（不连 RPC；做不到就说明原因，按代码静态推导出行结构并标 INFERRED）。再把这一行依次送进 watcher 的解析函数和 `validate_trigger(..., allow_timed=True)`（只调纯函数，不起进程、不 ssh、不签名），报告每层是 PASS 还是在哪里被拒。
3. 缺失或故障时的行为：分别列出以下情况发生时每层的反应（报警停机 / 静默不触发 / 崩溃）：文件不存在、文件为空、行缺字段、同步失败（rsync 错误被吞）、镜像断开、watcher 读不到新行超过 N 小时。规则（一级 11:00Z）：**入口必需字段缺失必须报警停机，不得静默**。逐条判定是否违反。
4. 给出修复清单（只写清单，不改代码）：哪层、改什么、≤多少行，并区分"属于真实发送路径（归 codex）"和"非发送路径"。

约束：不连网、不 ssh、不 RPC、不读 /home/ubuntu/rh/secrets 或任何 key；不修改仓库文件；只在 OUT 写。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 数字和结论必须来自你实际执行的命令或读到的代码行；不知道写 UNKNOWN。

DATA = /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c025/data
OUT  = /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c025/out
仓库文件路径相对于 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3

交付（OUT）：`c025_chain_check.py`（可复跑，打印每层 PASS/REJECT）、`field_contract.json`、`REPORT-C025.md`（≤40 行：契约表摘要、真实夹具逐层结果、缺失行为表 + 违规项、修复清单）。
验收：`python3 OUT/c025_chain_check.py` 可复跑，输出与报告一致。
