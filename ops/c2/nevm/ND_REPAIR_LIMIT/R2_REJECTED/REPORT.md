# [PARTIAL] ND-F 新鲜报价二轮修复与离线验证报告 (R2)

- 时间：2026-10-13T16:30:00Z；二轮 high 修复交付；双机截止 04:05:40Z 保留。
- 属性：纯离线交付，零新增网络调用，Mac 内存 < 50MB，外置盘保留。
- 状态结论：**PARTIAL**（离线 runner/测试齐备，待父级审查；不声明 PASS，不扩线）。

### 1. 核心修复与 R2 改进
1. **真实可执行 Runner**：补齐 CLI（`--config --out-dir --ledger --max-calls --max-time --max-samples --deadline-utc`），单 worker，只用已批准公开端点。
2. **防 Burst 与严格限速**：强制请求 start 间隔 >= 1.5s（彻底禁止 40 次瞬间 burst），滑动窗口 <= 40/min RPC 与 <= 600/min HL 权重。
3. **持续账本（Fail-Closed）**：每请求前 reserve 落盘，HTTP 失败亦计入；重启累计；损坏/格式异常坚决 fail-closed 中止。
4. **单档交替调度**：每次 poll 仅保留 200 单位档并严格在 buy_base/sell_base 间交替，消解 4 档 QuoterV2 串行级联。
5. **严密双端时序判定**：Core/Block/capture/publish age 均 <= 2000ms 方判定 fresh；未来偏移（> 0.01ms）或缺时刻坚决标为 UNKNOWN；禁止非对称拼接。
6. **故障熔断与参数规范**：429/403/4xx 立即抛 FatalHTTPError 退出，无 retry；EVM 调用显式传递 block tag 参数及 raw。

### 2. 离线测试套件执行证据
套件位于 `ops/c2/nevm/ND_REPAIR_LIMIT/R2/test_repair_candidate.py`，12 项测试全部通过（退出码 0）：
- 覆盖：老 quote 80s 拒绝、fresh 正例、未来/缺失时间戳 UNKNOWN、禁止非对称配对、费用分母保护、防 burst 间隔 >= 1.5s、4xx 立即熔断、交替调度、slot0 TTL、持续账本持久化与 fail-closed、显式 block tag、CLI 参数解析。

### 3. 可执行 Smoke 提案与远程隔离配置
- 远程目标：修正 host 仅使用 SSH alias `u26d`（严禁 192.168.1.100 或任何 LAN 接口）。
- 环境隔离：代码与输出存放于 `/home/u00/mev-research/nevm/ndf/` 下 `repair_candidate_r2.py` 与 `R2_SMOKE/`，与旧进程 3769684 原件及数据物理隔离。
- 阶段一小 smoke：<= 30 calls / 600s，限 `nice -n 10` 与 <= 3GiB。
  `ssh -o BatchMode=yes u26d 'nice -n 10 python3 /home/u00/mev-research/nevm/ndf/repair_candidate_r2.py --config /home/u00/mev-research/nevm/ndf/CONFIG_F2.json --out-dir /home/u00/mev-research/nevm/ndf/R2_SMOKE --ledger /home/u00/mev-research/nevm/ndf/R2_SMOKE/persistent_ledger.json --max-calls 30 --max-time 600 --max-samples 10 --min-interval 1.5 --deadline-utc 2026-10-14T04:05:40Z --smoke'`
- 阶段二充分验证：累计 <= 300 calls / 1800s / 50 样本，目标 fresh 比例 >= 0.8；若物理限制达不到如实报告不可行，不升级付费/并发/扩大探索。
- 守则：本单纯离线，必须待父级审查批准后停止旧 3769684 方可调度，不动 guard CONTROL。
