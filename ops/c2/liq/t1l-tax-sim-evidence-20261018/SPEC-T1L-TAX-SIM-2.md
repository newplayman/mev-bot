# 执行方式（最重要，先读）

**不要写方案、不要列任务清单、不要问"是否认可"、不要等待任何批准——没有人会回复你。** 直接开始执行，直到交付物全部存在、七项验证全部打印完为止。上一次运行只输出了一份"请审核方案"就退出了，那次记为不达标。本次若再以提问或方案结束，同样记为不达标。

# GOAL

对两个新增的 ERC-20 代币重复上一轮 `SPEC-T1L-TAX-SIM.md` 的全部测量（代码身份 + 代理闭包 + 差分转账模拟）。方法、节点、锚点、约束、禁令**与上一轮完全相同**，先把 `SPEC-T1L-TAX-SIM.md` 从头读一遍，本文只写不同之处。

你产出测量原件，判定由人做。不要写"零税""安全"这类结论。

# 本轮对象

```
T4  0x813D909Bec3d16C10a6e1E5e0a6725C332F735ba
T5  0x39dBED3a2bd333467115dE45665cC57F813C4571
```
收款方 R 不变：`0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`。

# 与上一轮的差异

1. **锚点不变**：仍用 `t1l-token-code-20261017/block-anchor.json` 里的 N = 90681149 = `0x567af3d`，hash `0x8482c3408786fc7f6e42847776b04bb7e14fae56512f67a1710c0d3cea797074`。所有读取与模拟都锚在这个块。
2. **代码身份与代理闭包要从头做**（上一轮没碰过这两个代币）：对 T4、T5 各做 `eth_getCode`（块 N）、三个代理槽读取；**并且必须对 runtime 反汇编做全合约 `DELEGATECALL` 扫描**——若出现 `PUSH20 <addr>` 紧接 `DELEGATECALL`（EIP-1167 最小代理），该 `<addr>` 就是真实实现，必须递归取其代码、槽位、反汇编、选择器表，直到没有下一层。上一轮漏掉这一步导致 T3 判错，这次不许漏。
3. **持币方 H 的候选**不再用固定 12 个池，改为：读本工作树 `ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/universe.json` 的 `supported_pools`，取 `token0` 或 `token1`（不区分大小写）等于该代币的所有池地址作为候选（T4 约 10 个，T5 约 17 个），逐个 `eth_call` `balanceOf`（块 N），选余额最大者为 H。把全部候选余额写进 `holders.json`。
4. 其余步骤（三档金额、五调用结构、`transferFrom` 尽力档、字段提取、禁令、验证）**逐字照上一轮**。

# 交付物

新目录 `t1l-tax-sim-2-20261018/`，结构同上一轮（`REPORT.md`、`holders.json`、`<Tn>/sim-*-{request,response,derived}.json`、`<Tn>/transferfrom-*.json`、每个取过代码的地址一个 `code-<addr>/` 子目录含 request/response/runtime.hex/runtime.asm/delegatecall-scan.json/selectors.json、`SHA256SUMS`）。可以复用上一轮的 `abi.py` 与 `disasm.py`（复制进来，不要改原件）。

`REPORT.md` 六节同上一轮；第 2 节改为"T4/T5 代码身份与代理闭包"，必须明确写出每个地址的 proxy_kind（`DIRECT` / `EIP1967` / `EIP1167` / 其它），以及 DELEGATECALL 扫描的计数与目标。

# 验证（输出到 stdout 末尾）

与上一轮的六项相同，路径换成 `t1l-tax-sim-2-20261018/`。另加第 7 项：对每个取过代码的地址，打印 `grep -c DELEGATECALL code-<addr>/runtime.asm` 的结果。
