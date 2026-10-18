# 执行方式（最重要，先读）

**不要写方案、不要列任务清单、不要问"是否认可"、不要等待任何批准——没有人会回复你。** 直接执行到交付物全部存在、验证全部打印完。以方案或提问结束 = 不达标。

# GOAL

对**五个新代币**（T6–T10）做与前三轮完全相同的测量：代码身份 + 代理闭包 + D′ 差分转账三档 + 两个方向补测。方法、节点、锚点、禁令沿用前三轮，先读：
- `SPEC-T1L-TAX-SIM.md`（方法、ABI 手搓、keccak 自检、禁令）
- `SPEC-T1L-TAX-SIM-2.md`（代码身份与代理闭包、DELEGATECALL/EIP-1167 递归、持币方从 universe 选）
- `SPEC-T1L-TAX-SIM-3-DIRECTIONS.md`（9 调用两方向结构、我方合约 K）

本文只写本轮对象和差异。你产出测量原件，判定由人做；不要写"零税""安全"之类结论。

# 对象

```
T6  0x15f3385625d7e364c5a6216fbbceadf10fa90e7d
T7  0x020bfc650a365f8bb26819deaabf3e21291018b4
T8  0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31
T9  0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3
T10 0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec
```
R = `0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`（我方 EOA）；K = `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`（我方合约）。
锚点不变：N = 90681149 = `"0x567af3d"`，hash `0x8482c3408786fc7f6e42847776b04bb7e14fae56512f67a1710c0d3cea797074`。

# 节点与方法

只连 `http://192.168.3.111:8547`。只许 `eth_getCode`、`eth_getStorageAt`、`eth_call`、`eth_simulateV1`，全部锚 `"0x567af3d"`。串行，总请求 ≤ 250。节点不可达就停，报告只写这件事。

# 步骤（每个代币都做全部五步）

1. **代码身份**：`eth_getCode`；记 runtime 字节长度、sha256、keccak256（keccak 自检：空串 = `c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470`，必须打印通过）。
2. **代理闭包**：读三个槽
   `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc`、
   `0x7050c9e0f4ca769c69bd3a8ef740bc37934f8e2c036e5a723fd8ee048ed3f8c3`、
   `0xc5f16f0fcc639fa48a6947836d9850f504798523bf8c9a3a87d5876cf622bcf7`；
   再对 runtime 反汇编做**全合约** `DELEGATECALL` 扫描（`PUSH20 <addr>` 紧接 `DELEGATECALL` = EIP-1167，`<addr>` 是实现）。任一槽非零或扫到字面量目标 → 对该地址递归做 1–2，直到无下一层。记 `proxy_kind`（`DIRECT`/`EIP1967`/`EIP1167`/其它）；扫到 `DELEGATECALL` 但目标不是字面量的，记 `DELEGATECALL_TARGET_UNRESOLVED`。最终实现的选择器表必须列出 `0xa9059cbb`/`0x23b872dd`/`0x70a08231`/`0x18160ddd` 是否存在。
3. **持币方 H**：候选 = ART 只读文件
   `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/universe.json`
   的 `supported_pools` 中 `token0` 或 `token1`（不区分大小写）等于该代币的全部池（预计 T6 4 个、T7 12、T8 10、T9 5、T10 10）。逐个 `eth_call balanceOf`，选余额最大者为 H，**优先取 `kind == "V3"` 的池**（若最大者是 V2 池，同时记下最大的 V3 池并用 V3 池做 H；`holders.json` 写明两者）。全部为 0 → `NO_HOLDER_FOUND`，跳过 4–5。
4. **D′ 三档**：每档一次 `eth_simulateV1`，5 调用结构逐字照 `SPEC-T1L-TAX-SIM.md` 步骤 3（`balanceOf(H)`、`balanceOf(R)`、`transfer(R,X)`、`balanceOf(H)`、`balanceOf(R)`），X ∈ {`1`, `10**12`, `BAL_H // 2`}；`BAL_H < 2` 只跑 X=1 并标 `BAL_TOO_SMALL`；`BAL_H < 2*10**12` 时 mid 档改为 `BAL_H // 4` 并标注。transferFrom 档照第一轮步骤 4（allowance 为 0 → `ALLOWANCE_UNAVAILABLE`，不得伪造）。
5. **两方向**：一次 `eth_simulateV1`，9 调用结构逐字照 `SPEC-T1L-TAX-SIM-3-DIRECTIONS.md`（X = `10**12`；若 `BAL_H < 2*10**12` 则 X = `BAL_H // 4` 并标注）。

硬性：每个 `eth_simulateV1` 的 `blockStateCalls` 长度 1，调用个数与顺序不变，无 `stateOverrides`/`blockOverrides`，`traceTransfers: true`，`validation: false`。

从**响应真实字段**导出 derived（字段同前三轮：status、各余额前后、Δ、exact_*、该代币发出的标准 Transfer 日志条数与 value、`from`/`to` 是否与调用一致；两方向的 `exact_A`/`exact_B`/`status_9`；响应 `parentHash` 与 `number`）。

# 交付物

新目录 `t1l-tax-sim-4-20261018/`：
- `REPORT.md`（中文，≤150 行）：§1 锚点复述；§2 每个地址代码身份与代理闭包（含 proxy_kind、DELEGATECALL 计数与目标、四选择器）；§3 持币方；§4 D′ 大表（代币/档/X/status/h_before/h_after/h_delta/r_before/r_after/r_delta/exact_sender/exact_recipient/日志条数/日志 value）；§5 两方向表（代币/exact_A/exact_B/status_9/日志 value/备注）；§6 我没能确定的事。
- `holders.json`；每代币 `<小写地址>/sim-{small,mid,large}-{request,response,derived}.json`、`sim-dirs-{request,response,derived}.json`、`transferfrom-*.json`；每个取过代码的地址 `code-<小写地址>/`（request/response getcode、三个 slot 的 request/response、runtime.hex、runtime.asm、delegatecall-scan.json、selectors.json）；`abi.py`、`disasm.py`（从 `t1l-tax-sim-2-20261018/` 复制，不改原件）；`SHA256SUMS`。

# 约束

只在 `t1l-tax-sim-4-20261018/` 下创建文件；不改任何既有文件；不装包（只用 Python 3 标准库）；不跑写入性 git；不启动后台进程、不等后台任务；不发明数字（报告里每个数都来自保存的响应）；不写判定性结论。

# 验证（stdout 末尾原样打印）

1. keccak 空串自检实际值。
2. `grep -c Overrides t1l-tax-sim-4-20261018/*/sim-*-request.json` 全为 0。
3. `grep -L '"0x567af3d"' t1l-tax-sim-4-20261018/*/sim-*-request.json` 无输出。
4. Python 读全部 response 重算：每代币打印 `CHECK <token> small=<bool> mid=<bool> large=<bool> A=<bool> B=<bool>`（bool = 两侧 Δ 都等于 X 且 status=0x1）。
5. 每个 `code-*/runtime.asm`：`grep -c DELEGATECALL`。
6. `shasum -a 256 -c t1l-tax-sim-4-20261018/SHA256SUMS | grep -vc ': OK$'` 为 0。
7. `git status --porcelain`。
