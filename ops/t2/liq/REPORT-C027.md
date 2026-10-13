[BLOCKED] C027 续6：批前 canonical 预飞失败，batch1 未启动；24 h 长录制已恢复

- 2026-10-12 14:42Z staging 证据：C020 controller/runtime/config、immutable R028 runner、r040 sidecar、root-launch SHA 均与已审版本一致；batch1 参数仍为 20 笔 `rh_official` / 0 ms。
- `stage-budget-proof.json` PASS：today `$0`、累计 `$0.0627742242384663010`，覆盖完整。fresh `r046_refresh_preflight.py` 返回 `approved_canonical_endpoint_or_auth_invalid`；未执行 C020 `--activate`，未签名、广播或开批。
- 按续6失败分支，经 guard 检查后于 14:48:04Z 用 accepted `recorder-pack/root-launch.py` 恢复 24 h 单连接录制；runtime PID 1014101、sidecar PID 1014104。当前录制目录 `/home/ubuntu/ohio_research/r046-longrec-c027-fallback-20261012T1445Z/run`，产出 gzip feed 文件；共享 feed lease 开启、小时尝试 3/6。
- C027 batch1 改至明天；本次没有批次开始/结束、触发、发送、结算或 gas。详细命令输出、SHA、闸门和失败证据见 [REPORT-T015.md](REPORT-T015.md)；此前续跑见 T012–T014 与 C027-PREFLIGHT。

## 续7进展（14:53Z 起）

- 定位续6刷新失败：校验在 HTTP 前拒绝，原因是把 C020 fund config（canonical auth 为 key3 `bearer_file`）传给要求 `auth=none` 的 `r046_refresh_preflight.py`；并非已观察到的 HTTP 401/403。代码未改。
- 可见 key2/L-B 共享 CU 台账累计 43,790（截至 2026-10-12 01:59Z，低于 760k 硬停）；该台账并非账户全局账单，顾问记录的 679k/800k 仍是较新的全局参考值。未发起 key2 调用。
- 一次只读 `rh_official` `eth_getTransactionCount(pending)` 返回 HTTP 200、nonce 256。全套本地 mock 激活 E2E 正在执行；未建立新的真实 feed 连接、未签名或广播。
- 续7首轮 mock 全套 8/8 PASS，正例 20/20 模拟结算、30 s cadence、nonce 256→276，gas `420000000000 wei`；未签名或广播。顾问要求 nonce 取实际发送 endpoint，现源代码从 canonical 取值；controller 最小修复 + 正反例回归测试已在本地起第二轮 full mock，等待测试和一级快审，未部署。
- 续7二轮 mock 全套 **9 passed / 611.40s**；真实 sidecar golden fixture；fake transport/sign/broadcast only。Controller SHA `200e74e89c85a07259e10ed73c2139fcd5e4c073a5ff508b6c4b079552ecc4cf` 与一级 15:15Z 快审一致。
- 新机隔离 C020 candidate 已部署该 SHA；immutable R028 runner `99f9b550…b25ef`、sidecar `4e935986…8bb25`、registry `407f9c8c…140a1f` 均匹配。controller config SHA `d698ca19…9068b`，fund config SHA `79b703c3…0e875`；batch policy 固定 batch1 / 20 / `rh_official` / 0 ms / EOA 零值自转账 / 日累计 gas `$1/$3` / 1800 s。
- Fresh stage-budget **PASS**：proof SHA `345111ec51997633e93e101ea046dac079dc08c94cc18ffbc2d513a59136e6ec`，coverage complete、今日 `$0`、累计 `$0.0627742242384663010`。key2 最新全局可见记录 13:21Z 仍低于 760k 停线值；L-B 专线账本 43,790（01:59Z）仅是子账。
- 远端 `--verify-only` 正确 controller config 后 PASS：仅 batch1，20 个 rh_official、全 0 ms，network/key/signing/broadcast=false。首次误传 fund 子配置被 schema 拒绝，未联网；首次 guard status cwd/PYTHONPATH 错误，未联网，已按 accepted 环境重跑。
- 当前新机 c109 文件 0 B / inode 2895564；C006 watcher pending/plans/attempts 全空；PROBE_STOP 与 FEED_FROZEN absent。长录制 PID 1014095/1014101/1014104 仍持有唯一 feed lease；正式 activate 前须 SIGTERM 停止并确认 lease 释放。真实 batch1 尚未启动。
- 15:34Z 前 SIGTERM wrapper PID 1014095 后，runtime/sidecar 被托管为 PID 1014101/1014104、lease 未释放；随后对 runtime 1014101 发 SIGTERM，guard 显示无活动 lease（1 stale）。旧 run 目录含 3 个失败启动残件，保留不改；新运行使用独立 record_root / spool / proof 路径及唯一 task_run_id，策略字段逐项断言不变。
- 15:38Z C020 首次 `--activate` 在启动 feed 前因 `accepted runner import failed: ModuleNotFoundError: No module named 'scripts'` fail-closed；guard attempt 仍 1、active lease 空，无签名/广播。无网络 import 复现：`PYTHONPATH=candidate` 失败；切为 immutable runner `src` 根后 accepted runner、`r028_funds_path` 与 `r011_send_prepare` 导入 PASS。将仅修正 PYTHONPATH 后继续。
- 15:41Z 第二次启动已通过 runner import，但 accepted sidecar 在本地 Unix socket 创建时因 `path must be shorter than SUN_LEN` 退出；feedguard attempts 1→2、active lease 空，无 feed 握手、签名或广播。根因为 record_root 太长；将仅缩短 record_root 路径后继续，策略参数不变。

## C027 后续：启动环境离线核验（本轮）
- SSH 只读检查通过：immutable runner 的 PYTHONPATH 与导入、root-launch 环境变量（URL 只核对主机名，未输出凭据）、`PYTHONDONTWRITEBYTECODE=1`、record_root 权限/匿名写入均 PASS；sidecar socket 路径 76 bytes (<104)。runner/sidecar/root-launch SHA 继续匹配已审值。
- 两次诊断调用失误（PYTHONPATH 设置时机、runner 路径缺 `/src`）发生在离线检查，无 feed 连接；修正调用后完整检查 PASS，见 [REPORT-T016.md](REPORT-T016.md)。
- 本轮没有 `--activate` 或真实 feed 尝试。AGENTS.md 安全硬线及协议官方 feed 直连禁令阻止激活，至少保留 1 次 feedguard 额度供长录制恢复；C020 batch1 未运行。
- 16:12Z fresh stage-budget 首次 BLOCKED：新目录未预建独立空 `validation-journal.jsonl`，helper 因此拒绝；无 feed/RPC/key/sign/broadcast。按其明确输入契约补空文件后只重跑该预飞 helper，证据续记 T017。

## 2026-10-12 16:17Z C027 batch1 结果
- 用户授权后，fresh budget/config/ProductionBackend 预飞通过；新鲜 quote 和运行配置 SHA、所有输入路径变化及离线检查见 [REPORT-T017.md](REPORT-T017.md)。
- 单次激活 16:16Z 启动；nonce 256 `rh_official` send 返回 hash 后，receipt recovery 超时并记录 UNKNOWN。两端点查 transaction/receipt 均未找到，nonce pending/latest 仍 256、余额未变；gas/最终性 UNKNOWN。controller 已退出，feed lease 释放。无重试、无第二批、未释放 nonce。
- 事后 feedguard 2/6、ban=null、连续失败2、无活动 lease、退避约456s。批后2分钟重起长录制受 feedguard 强制退避阻止；不绕过，退避结束后恢复只读 24h 录制并补齐 PID/目录/首文件大小。
- 16:27:43.594Z 批后只读录制已按 accepted `recorder-pack/root-launch.py` 重起 24h 单连接；wrapper/runtime/sidecar PID `1137834/1137836/1137838`，record_root `/home/ubuntu/ohio_research/r046lr-c027-postunknown-20261012T1625Z/recording`，socket 98 bytes，首个 gzip 文件 `feed-20261012T16-0000.jsonl.gz` 185145 bytes。Feedguard 3/6、一个 live lease、无 ban。由于 nonce UNKNOWN 后 600s 强制退避，批后两分钟目标无法满足；未清锁或绕过。
- 16:28Z 末次只读对账仍未发现交易/回执，rh_official pending/latest 256/256，canonical balance 与批前相同；最终发送/receipt/gas 维持 UNKNOWN。详见 [REPORT-T017.md](REPORT-T017.md)。
