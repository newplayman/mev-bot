[BLOCKED] T273 唯一 live smoke 命令在 signer 阶段失败；未提交交易，不重试

## 结果

- 2026-10-16T09:03:53Z 按用户 T273 原文唯一 live argv 执行；最终 gate5 原件确认同一版本、bootstrap 在有效期内。远端程序退出码 2。
- 实盘预签闸通过：block 89957361，nonce latest=pending=319，baseFee 20,078,000 wei，maxFee 60,000,000 wei，费用上界 9,360,000,000,000 wei；余额 1,798,090,000,727,195 wei。签前 proof SHA256 `a9bd346b05dc2889bbfae3e5429badf0e0c223e7880417e60797967d04d3bf69`。
- 后续错误为 `SIGN_FAILED_REDACTED`。签名器方法被调用但未成功返回 raw transaction；没有调用 submit，`submit-audit.jsonl` 不存在，未观察到 smoke tx hash。不能据此声称 signer 内部从未生成过任何签名字节。
- CLI 输出附带 `key_read=false;sign=false;send=false`，但其中 `key_read=false` 与代码控制流不符：`signer_factory()` 先构造 `R2FileSigner`，其构造器读取 key 文件；随后才调用 `sign_transaction()`。外层异常处理无条件打印 `key_read=false`，因此该字段不作为“未读 key”的证据。key 仅由程序按原文件引用读取，未打印或复制内容。
- 共享 ledger 已追加 reservation `rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb`，nonce 319，stage smoke，`max_cost_wei=9360000000000`；并追加 `unknown`（reason `RunBlocked`、`terminal=false`）。未写 actual fee/tx hash；按保留额度处理，不记零、不释放、不重建账本。
- 本次唯一命令已用。**不重试、不换 nonce、不替换、不回退路由**；等待一级审查 signer 失败原因及 UNKNOWN 账本后续处理。未签名成功、未发送、未部署，也未改 STOP 或启停服务/feed。

## 原始证据

- gate5：`ops/c2/liq/reviews/T1-SMOKE-FINAL-GATE5-20261016T090113Z/FINAL-REVIEW.md`（ACCEPT；源码 SHA 与 T361 候选一致；bootstrap 有效至 2026-10-17T00:00Z）。
- 远端执行目录：`/home/ubuntu/ohio_research/rh-smoke-t273-20261016T000000Z/execution/live-out-001/`，含 41 个只读 RPC request/response、`pre-sign-proof-a90a1e3e7d2a4413b841221ad93f37cd.json` 和 `final-sign-gate.json`；`submit-audit.jsonl` 缺席。ledger 尾部已只读核实为既有 CREATE settle、上述 smoke reserve、上述 smoke unknown。
- 本地命令 stdout：`ops/t2/liq/T273-LIVE-001.stdout`，SHA256 `0b0e46526189b047908904b0d848d1463a1fa15bf670431d5d74b0e09204a576`；stderr 为空，SHA256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`；exit 文件为 `2`，SHA256 `53c234e5e8472b6ac51c1ae1cab3fe06fad053beb8ebfd8977b010655bfdd3c3`。

## 后续

保持非终态 UNKNOWN 和费用预留。收到一级 2026-10-16T09:09Z 只读根因结论后，补充如下：

## 一级只读根因与链上核验补充（09:07–09:09Z）

- 根因为部署证据中的 `to` 为全小写；`R2FileSigner.sign_transaction` 将其交给 eth-account 0.13.7 后触发 EIP-55 字段校验 `TypeError`，被包装为 `SIGN_FAILED_REDACTED`。一级用合成 key 复现：小写地址拒绝、EIP-55 校验和地址签名成功。未用合成 key 触碰生产 signer。
- 按一级证据和调用顺序，记为 **key 已读、签名未成功返回、未发送、0 花费**。原 CLI 的 `key_read=false` 是异常处理器的固定文本，不代表实际 key 读取状态。
- 一级在 09:07–09:09Z 只读核实：nonce latest=pending=319，余额仍为 `1798090000727195 wei`，与 readonly 时逐 wei 相同；无 `submit-audit.jsonl`。因此本次没有链上交易或 gas 支出。
- 账本 seq3 的 reserve 与 seq4 `unknown`（`terminal=false`）仍保留，金额 `9360000000000 wei`。本次未写生产账本终态、未释放额度，也未重试。
- 根因修复超出 T273 原文列明的四项代码范围；本次一级消息标为“非执行指令”。因此本报告只记核验事实，不改代码或账本。后续修复及 UNKNOWN 终态按 `ops/c2/liq/INBOX.md` 末节审计办理；当前仍无重跑或再次发送授权。

补充原件：`ops/c2/liq/t425-smoke-sign-failure-readonly-20261016T090750Z/`；一级处置条目：`ops/c2/liq/INBOX.md` 2026-10-16T09:09Z。
