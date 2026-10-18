# 执行方式（最重要，先读）

**不要写方案、不要列任务清单、不要问"是否认可"、不要等待任何批准——没有人会回复你。** 直接执行到交付物全部存在、验证全部打印完。以方案或提问结束 = 不达标。输入文件 SHA 不符或节点不可达 → 立刻停下，把这件事写成 REPORT 的唯一内容。

# GOAL

对影子 24h run `20261017T045044Z` 的 would-send 固定人口做 POSTHOC 复算：取**最后 20 条**，逐条核 (1) calldata 是否与 journal 逐字绑定（BOUND），(2) 在该候选的观测块上用真实合约 `eth_call` 是否成功。你只产出测量原件与计数，判定由人做；不要写"通过""可以放行"之类结论。

# 输入（本工作树内，只读）

- `t1m-posthoc-24h-input/would-send-events-191.jsonl`，sha256 `5f038d923a59cc75e665c939dcbcec465b3e8c729c8a353428d91eb3ee436dd5`（191 行，每行一个事件；calldata 在 `would_send.calldata_hex`，还有 `would_send.calldata_sha256`、`would_send.calldata_bytes`、`would_send.signed_tx_sha256`、`would_send.sequence`、`block`、`block_hash`、`exec_sim.estimated_net_profit_wei`）
- `t1m-posthoc-24h-input/nodestate-would-send-journal.jsonl`，sha256 `7ef2f71ccb406f106c0595a5260873f441277bb2607ea3537f1d53984ed9ee39`（191 行，字段 `event_id, nonce, sequence, signed_tx_sha256, calldata_sha256, fee_wei, gross_profit_wei, epoch`）

先 `shasum -a 256` 两个文件并与上面比对，打印结果。

# 样本定义（固定，不得改）

journal 文件的**最后 20 行**（第 172–191 行，按文件行序）。每行用 `signed_tx_sha256` 在事件文件中找唯一匹配的事件；找不到或不唯一记 `JOIN_FAIL`（计入分母，不跳过）。

# 每条做两件事

**(1) BOUND**：`raw = bytes.fromhex(calldata_hex[2:])`；记录 `len(raw)`、`sha256(raw)`；`bound = (sha256(raw) == 事件.calldata_sha256 == journal.calldata_sha256) and (len(raw) == 事件.calldata_bytes)`。

**(2) eth_call**：节点只许 `http://192.168.3.111:8547`，方法只许 `eth_blockNumber`（开头查一次）与 `eth_call`。
```json
{"jsonrpc":"2.0","id":1,"method":"eth_call","params":[
  {"from":"0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A","to":"0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE","value":"0x0","data":"<calldata_hex 原样>"},
  "<hex(事件.block)>"]}
```
不得带第三个参数（state override），不得改 calldata 一个字节，块号必须是该事件自己的 `block`（十六进制字符串）。若节点 head < 事件块 + 10，该条记 `NODE_LAGGING` 不发请求。
记录：逐字请求、逐字响应；`call_ok = ("result" in 响应 and 响应.result == "0x" and "error" not in 响应)`；若有 `error`，原样记录 `error.message` 与 `error.data`，若 `error.data` 以 `0x08c379a0` 开头则按 `Error(string)` 解出原因字符串。

串行，总请求 ≤ 25。

# 交付物：新目录 `t1m-posthoc-24h-20261018/`

- `sample.json`：20 条，每条 `{journal_line, sequence, signed_tx_sha256, event_block, event_block_hash, t_wall, calldata_bytes, calldata_sha256_recomputed, bound, call_request_path, call_response_path, call_ok, error_message, revert_reason, estimated_net_profit_wei}`
- `calls/<序号两位>-request.json`、`calls/<序号两位>-response.json`
- `REPORT.md`（中文，≤80 行）：输入 SHA 核对结果；节点 head；一张 20 行表（序号/sequence/块/BOUND/call_ok/revert 原因/预估净利）；三个计数 `BOUND n/20`、`call_ok n/20`、`BOUND 且 call_ok n/20`；"我没能确定的事"。
- `SHA256SUMS`（覆盖本目录全部文件，路径相对本目录）

# 约束

只在 `t1m-posthoc-24h-20261018/` 下建文件；不改输入文件与任何既有文件；不装包（Python 3 标准库）；不跑写入性 git；不启动后台进程；不发明数字；不写判定性结论。

# 验证（stdout 末尾原样打印）

1. 两个输入文件的 `shasum -a 256`。
2. `grep -c '"0x' t1m-posthoc-24h-20261018/calls/*-request.json | head -3` 以及 Python 断言每个请求 `params` 长度恰为 2、`params[1]` 等于对应事件块号的十六进制、`params[0].data` 与事件 calldata_hex 逐字相等，打印 `REQ_SHAPE_OK`。
3. Python 从 `calls/*-response.json` 重算 `call_ok` 并与 `sample.json` 对照，打印三个计数。
4. `cd t1m-posthoc-24h-20261018 && shasum -a 256 -c SHA256SUMS | grep -vc ': OK$'` 为 0。
5. `git status --porcelain`。
