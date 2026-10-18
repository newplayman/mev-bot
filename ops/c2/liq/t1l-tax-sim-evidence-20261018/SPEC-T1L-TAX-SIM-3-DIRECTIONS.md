# 执行方式（最重要，先读）

**不要写方案、不要列任务清单、不要问"是否认可"、不要等待任何批准——没有人会回复你。** 直接执行到交付物全部存在、验证全部打印完。以方案或提问结束 = 不达标。

# GOAL

补 D′ 差分转账模拟漏掉的两个方向。前两轮只测了"池 → EOA"一个方向（`from=持币池，transfer(to=我方 EOA)`）。收税代币最常见的写法恰恰区分方向：`to == pair` 收卖税、`from == pair` 收买税、`isContract(to)` 反机器人、`isExcludedFromFee[pair]`。本轮对**五个代币**各补两步，仍是纯只读、无 override、同一锚定块。

先读 `SPEC-T1L-TAX-SIM.md`（方法、节点、禁令）与 `SPEC-T1L-TAX-SIM-2.md`（第 2 轮差异），本文只写新增部分。

# 对象（五个代币，持币方 H 沿用前两轮 `holders.json` 选中的那个）

```
T1 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73   H 见 t1l-tax-sim-20261017/holders.json
T2 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168   H 见 t1l-tax-sim-20261017/holders.json
T3 0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18   H 见 t1l-tax-sim-20261017/holders.json
T4 0x813D909Bec3d16C10a6e1E5e0a6725C332F735ba   H 见 t1l-tax-sim-2-20261018/holders.json
T5 0x39dBED3a2bd333467115dE45665cC57F813C4571   H 见 t1l-tax-sim-2-20261018/holders.json
```
我方 EOA `R = 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`；**我方合约** `K = 0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`（块 N 上已部署、有代码）。
锚点不变：N = 90681149 = `0x567af3d`。

# 每个代币发**一次** `eth_simulateV1`，同一个 `blockStateCalls[0].calls` 里按序放 9 个调用（X 固定取 `10**12`）

| # | from | 调用 | 目的 |
|---|---|---|---|
| 1 | H | `balanceOf(H)` | 基线 |
| 2 | H | `balanceOf(K)` | 基线 |
| 3 | H | `transfer(K, X)` | **方向 A：池 → 合约**（测 `isContract(to)` / `from==pair`） |
| 4 | H | `balanceOf(H)` | |
| 5 | H | `balanceOf(K)` | |
| 6 | **K** | `transfer(H, X)` | **方向 B：合约 → 池**（测 `to==pair` 卖税）。`from` 设为合约地址 K；`eth_simulateV1` 允许任意 from，不需要签名 |
| 7 | K | `balanceOf(K)` | |
| 8 | K | `balanceOf(H)` | |
| 9 | K | `transfer(R, X)` | 若 K 在步骤 3 后还有余额，再测一次"合约 → EOA"（可选对照）；K 余额不足时此步 status 可能失败，如实记录，不算失败 |

硬性要求同前：`blockStateCalls` 长度 1，`calls` 恰好 9 个顺序不变，无 `stateOverrides`/`blockOverrides`，锚点 `"0x567af3d"`，`traceTransfers: true`，`validation: false`。

从**响应真实字段**导出并记录（每个代币一个 `derived.json`）：
- 方向 A：`status_3`、`h_delta_A = bal1 − bal4`、`k_delta_A = bal5 − bal2`、`exact_A = (h_delta_A == X and k_delta_A == X)`、步骤 3 的标准 Transfer 日志条数与 value
- 方向 B：`status_6`、`k_delta_B = bal5 − bal7`、`h_delta_B = bal8 − bal4`、`exact_B = (k_delta_B == X and h_delta_B == X)`、步骤 6 的 Transfer 日志条数与 value
- 步骤 9：`status_9`、日志 value（仅记录）
- 响应的 `parentHash`（应等于锚点哈希 `0x8482c3408786fc7f6e42847776b04bb7e14fae56512f67a1710c0d3cea797074`）与 `number`（应等于 `0x567af3e`）

# 交付物

新目录 `t1l-tax-sim-3-20261018/`：`REPORT.md`（≤80 行，中文，含一张 5 行表：代币 / exact_A / exact_B / status_9 / 日志 value / 备注）、每代币 `<小写地址>/sim-dirs-{request,response,derived}.json`、`SHA256SUMS`。复用前两轮 `abi.py`（复制进来，不改原件）。

# 约束

同前两轮：只读 RPC（`eth_simulateV1`、`eth_call`），只连 `http://192.168.3.111:8547`，不装包，不改既有文件，不跑写入性 git，不写判定性结论（"零税""安全"之类不得出现），不发明数字。

# 验证（stdout 末尾原样打印）

1. `grep -c Overrides t1l-tax-sim-3-20261018/*/sim-dirs-request.json` 全为 0。
2. `grep -L '"0x567af3d"' t1l-tax-sim-3-20261018/*/sim-dirs-request.json` 无输出。
3. 用 Python 读五个 response，重算 `exact_A`/`exact_B` 并与 derived 对照，打印五行 `CHECK <token> A=<bool> B=<bool>`。
4. `shasum -a 256 -c t1l-tax-sim-3-20261018/SHA256SUMS | grep -vc ': OK$'` 为 0。
5. `git status --porcelain`。
