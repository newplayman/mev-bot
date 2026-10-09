[DONE] Timer 核心只读抽查（快照 2026-10-09 08:00:15 UTC）

范围：只读审查 `wt-liq-l1-timer/bot/liq_wsnet/`、相关 SPEC/测试；未运行测试、未访问 RPC/SSH、未读取密钥。工作树为 dirty 且 agent 正在修改，以下是该时点代码快照，需修复后复核，不代表后续版本状态。

## 结论与阻断项
- **ABI 只能部分确认**：`intent.py:19-20,28-44` 固定构造 `liquidate(((address,address,address,address,uint256),address,uint256,uint256,uint256)[])`，selector 由该字符串本地算出，参数按 tuple 编码；工作树中未找到 `contracts/LiqWsNet.sol` 或 ABI artifact，不能确认实际合约 ABI/部署地址匹配。SPEC 仅描述批量 marketParams/borrower/amount/minProfit，见 `docs/onchain-research/20261009/SPEC_L1_WSNET_LIQUIDATOR_CN.md:13-19`。**需合约源码/ABI 对照后才能验收 calldata。**
- **签名身份绑定不足（阻断未来实盘接线）**：签名后 recover 与临时 signer 地址比对，且校验 chainId/value/selector，见 `intent.py:47-70`；但 `to` 只验 20-byte 格式，未对批准的 executor 地址做 allowlist，requests 也未核对与 event borrower/market 一致（`cli.py:57-62`、`intent.py:28-44,53-69`）。当前没有真实 key 加载路径（`cli.py:100-106,127-128`），因此这是当前影子签名身份控制的缺口及解除硬禁前的阻断项。
- **LIVE_STOP 检查粒度不足**：启动和每个 while 轮次开头检查（`cli.py:117,136-138`），但一轮会顺序处理所有 due attempts；进入 `process_attempt` 后在费用核算、guard 预留、calldata 构造和签名前均不复查（`cli.py:39-62,158-198`）。STOP 在轮内出现不会阻止后续签名。当前广播结构仍硬拒绝，见下项；修复需在每次 attempt 入口与签名前检查。
- **nonce 有冲突与恢复缺口**：nonce 缓存键是 `(event_id, slot)`，每个新事件会重新取该 call spec 的同一 `nonce_by_slot[slot]` 初值，无法保证同一 signer 跨事件 nonce 唯一（`cli.py:128-130,174-184`）。缓存只在内存中；重启也无法恢复 next nonce。需跨事件按 signer/slot 管理并持久化或可靠重取。
- **重启/崩溃恢复不完整**：prediction byte offset、`seen`、`pending`、nonce cache 都是进程内变量，启动从 `args.offset`（默认 0）重读（`cli.py:128-133,137-157`）；intent index `load_intents()` 定义但未用于恢复（`cli.py:27-35,122-123`）。guard 状态仅在整批 due 处理后 `save`，attempt/gas 预留到批末才落盘（`cli.py:55-56,158-198`；`safety.py:71-86`），崩溃窗口可能丢失预算/次数并重放预测。需要原子检查点与重启去重策略。
- **调度等待/过期**：代码按 epoch 计算 offset 并对未来 due 睡眠；过期任务现已在 due 执行前用 `is_stale_schedule` 判定，`STALE_SCHEDULER` 后跳过（`timer.py:115-123`、`cli.py:147-167,205-210`）。这比先前 07:59:34 UTC 抽查快照增加了执行前迟到检查；本报告不将该暂态缺口列为当前失败。预测输入偏移仍不持久化，重启行为见上项。
- **gas worst-case**：每笔计算 `gas_limit*gas_price_wei*ETH/USD` 并要求 `worst_case_gas_usd` 不低于计算值，Guard 预留后检查日预算（`cli.py:42-56`、`safety.py:47-55`）。属于调用方提供的 gas/价格上界，不会自行核验 RPC 当前费率；配置若陈旧，实盘成本上界不成立。guard 末批落盘缺口见上。
- **零广播结构有效**：`broadcast()` 无论输入均抛错（`safety.py:89-91`）；`process_attempt` 只吞掉该固定拒绝后才可能走 `eth_call`，意外返回会再次拒绝（`cli.py:74-97`）；`--real` 无条件退出且不打开 key（`cli.py:100-106`）。因此本快照没有发送交易的代码路径；eth_call 是唯一 RPC 适配，见 `simulation.py:15-56`。
- **心跳**：每轮完成 guard save 后追加 heartbeat，含 seen/pending/RPC/broadcast 计数（`cli.py:198-202`）；它不含 last prediction offset、最近成功时间或错误状态，且单轮阻塞时不会刷新。可作存活信号，不能单独证明预测消费无滞后。

## 复核提示
- 08:00:15 UTC 的读取期间文件正在变化：08:00:15 快照已出现 `is_stale_schedule` 与 `STALE_SCHEDULER`，较 07:59:34 快照新增；测试也处在同步更新期。此次未执行测试，需 agent 修复冻结后再做 diff/行号与测试抽查。
- 文件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-timer/bot/liq_wsnet/{cli.py,timer.py,safety.py,intent.py,simulation.py}`。

## 冻结提交复核（2026-10-09 08:06:30 UTC；`ebffe3d7d3c6e48974625d8dee890bea93f1628a`；HEAD 一致、`git status --short` 空）
- **已修：STOP** 在 `process_attempt` 入口与签名后各检查一次（`bot/liq_wsnet/cli.py:40-46,76-83`）；while 每轮仍检查（`:192-194`）。广播前存在落日志窗口；由于 `broadcast()` 永远抛错且 `--real` 无条件退出（`safety.py:127-129`、`cli.py:153-159`），当前不可发送。若将来加真实 transport，还须在真正 transport 调用前再查 STOP。
- **已修：nonce 跨事件唯一/保存**：`Guard.next_nonce` 依 signer slot 递增并由 guard journal 持久化（`safety.py:71-75,110-124`）；调用前保存（`cli.py:236-248`）。但 slot 依赖每份 call spec 的初始 nonce，而签名账户目前每次启动随机 `Account.create()`（`cli.py:182,238-245`）；当前只适合模拟，不能作为稳定 EOA 的 nonce 方案。
- **部分修：重启状态**：offset、seen events、pending、nonce、gas 与尝试计数都进 journal，append 后 flush+fsync（`safety.py:86-124`；`cli.py:182-195,214-224`）；每次 attempt 前保存预留（`cli.py:71-75`）。崩溃在 pending 已移除并保存、但 attempt 尚未签名前，会使该任务既不在 pending 又因 seen 被跳过（`cli.py:220-229`），属于安全侧丢机会，应记明确 abandoned/crash 状态；append journal 没有跨进程锁/原子并发约束，需单实例运行。
- **部分修：intent 崩溃顺序**：guard/nonce 先持久化，签名后再写 intent，之后才触碰硬拒绝广播边界（`cli.py:72-100,244-248`），次序不可能广播后遗失 intent（因为当前没有广播）。`append_jsonl` 未 flush/fsync（`cli.py:21-25`），若将来实现发送，intent 记录可能在进程崩溃时丢失；真实发送不得沿用此持久化边界。
- **已修：请求目的身份限制**：executor 与 CLI 提供的 approved address 匹配；event_id、market、单 borrower 及四个 Morpho market 参数/LLTV 均核对（`cli.py:44-58`）。但 approved address 是启动参数，未在此程序内绑定已部署地址/runtime hash。
- **未解决：runtime code / owner 证据不可信任输入**：模拟要求 `runtime_code_hash_verified` 和 `owner_verified` 布尔值及 hash/owner 文本（`cli.py:103-117`）；只有 state_override 模式会本地重算 override code hash（`:125-133`）。local_fork 只校验 RPC hostname 是 loopback（`:118-124`），代码未做 `eth_getCode`/owner 查询（EthCallOnly 限定 eth_call：`simulation.py:31-49`）。因此 code/owner 实际身份 UNKNOWN，输入字段不能当链上验证证据。
- **eth_call 结果严格未证成成功**：RPC `0x` 返回 `EMPTY_RETURN_UNVERIFIED`，非空返回 `RETURN_UNVERIFIED`（`simulation.py:60-69`）；runner将结果原样落日志且一律 `guard.record_result(False)`（`cli.py:134-148`），不会把“调用未 revert”报成成交/成功。对于 void `liquidate`，是否发生清算需额外事件/余额/trace 证据；本代码目前没有，故该项 UNKNOWN、不能验收成功。
- **calldata ABI 仍为阻断**：`intent.py:19-44` 仍仅本地拼签名/ABI编码；冻结工作树无 `contracts/LiqWsNet.sol` 或实际 ABI artifact，不能证明 selector/tuple 与目标合约吻合。

冻结版较前报告修正了 STOP 检查、nonce 跨事件状态、durable guard/pending 恢复和调用身份限制；在取得真实目标 ABI/runtime/owner 证据及明确的 void-call结果验收证据之前，只能作为零广播模拟器，不具备可验收的合约执行证明。
