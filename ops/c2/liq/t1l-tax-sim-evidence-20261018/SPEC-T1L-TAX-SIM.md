# GOAL

用真实节点输出直接测量三个 ERC-20 代币在转账时**是否会扣费**。方法是差分模拟：在同一个区块状态里先读余额、再转账、再读余额，看减少量与增加量是否都恰好等于转账额。

这是纯只读、不花钱、不签名的测量。你产出测量原件，**判定由人做** —— 你不要写"该代币零税""安全""无问题"这类结论。

# 上一轮的教训（必读，别重犯）

上一轮做的是静态反汇编切片，失败了：从 `transfer` 入口走控制流，遇到栈上跳转就停，结果切片只覆盖 1.36% 且 `SSTORE` 计数为 0 —— 遍历根本没进函数体。solc 编译产物的内部函数返回一律是栈上跳转，所以那条路走不通。**本轮不要再做切片可达性分析。**

上一轮还有一个硬错误：代币 `0x2e8c31162b855a2ffa90f6f8634643ad6f111e18` 被判成 `DIRECT`，理由是三个常见代理槽都是零。但它 44 字节的 runtime 是 EIP-1167 最小代理：
```
0x3d3d3d3d363d3d37363d73 3be8b97fd0e713b5abe0649fa830223b6b4bc599 5af43d3d93803e602a57fd5bf3
```
`PUSH20 0x3be8b97f...` 紧接 `DELEGATECALL` —— 真正的实现是 `0x3be8b97fd0e713b5abe0649fa830223b6b4bc599`，而它从没被取过代码。本轮必须补上。

# 前提：复用已有锚点

上一轮的锚点原件在 `t1l-token-code-20261017/block-anchor.json`：
```
N = 90681149 = 0x567af3d
block_hash = 0x8482c3408786fc7f6e42847776b04bb7e14fae56512f67a1710c0d3cea797074
```
**本轮全部读取与模拟都用这同一个 N**，不要重新取 head、不要换块。先读那个文件确认这两个值，并在你的报告里复述。

# 节点

```
http://192.168.3.111:8547
```
`curl -s -m 20 -H "Content-Type: application/json" -d '<json>' <url>`。我们自己的归档节点，无限速，但请串行、总请求数控制在 150 次以内。只许用这些方法：`eth_getCode`、`eth_call`、`eth_simulateV1`。**不得用任何其它方法，不得连任何其它主机。** 节点不可达就立刻停下，把这件事写成报告的唯一内容。

# 对象

三个代币（T 开头是我给它们的代号，报告里请沿用）：
```
T1  0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73
T2  0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168
T3  0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18
```
收款方 R（我们的 EOA，块 N 上不持有这些代币）：
```
R   0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A
```
候选持币地址（池子，用来当转出方 H）：
```
0x0759985D218520B758d257D17C8b1e8050adf42C
0x153cd4CDAAa208C30cFFa65A8ca168c72eA3f4df
0x16679e2ac1A798865eCf1c1639e67693ddB1C220
0x52e65B17fB6E5BA00Ed806f37Afcd2DaA50271Ca
0x61e1210D8826d9B83702A5C833BBB541eB67B9D6
0x647bfD55CC873F3a4165064CF423D505D95289CD
0x8C6A1726427e088575D39d6f0e2Ff6bD892b3FEa
0xC2eD0B7255182D216da1904DCA43919a14A80bDe
0xc4a21f9d6485FC5893DD4A491B320a83DAF4Da1D
0xD78480CAFEf722D75519e13B9f516e5704D0D659
0xF4D0171f995D576b972Aa982080eAf4dA456Cf9e
0x4c84F2CF264D561B8441C14Ec2306e1bCeA6cfba
```

ABI 编码你自己手搓，用标准库就够：
- `balanceOf(address)` → `0x70a08231` + 地址左填充到 32 字节
- `transfer(address,uint256)` → `0xa9059cbb` + 地址(32B) + 金额(32B)
- `allowance(address,address)` → `0xdd62ed3e` + 两个地址各 32B
- `transferFrom(address,address,uint256)` → `0x23b872dd` + 两地址各 32B + 金额 32B
- 标准 `Transfer` 事件 topic0 = `0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef`

# 步骤

## 步骤 1：补 T3 的实现代码

对 `0x3be8b97fd0e713b5abe0649fa830223b6b4bc599` 做 `eth_getCode`（块 N），保存逐字请求/响应，记 runtime 字节长度、`sha256`、`keccak256`。再读它的三个代理槽（`0x360894a1…`、`0x7050c9e0…`、`0xc5f16f0f…`，完整槽值见上一轮原件里的请求文件格式）确认是否还有下一层代理；若非零则继续递归。

另外，用上一轮已有的 `disasm.py` 对它反汇编，并在**全合约范围**（不是切片）扫描：所有 `DELEGATECALL` 的 pc 与其紧前 `PUSH20` 字面量（若有）；以及选择器分发表里是否存在 `0xa9059cbb`、`0x23b872dd`、`0x70a08231`、`0x18160ddd`。

## 步骤 2：给每个代币挑一个转出方 H

对每个代币 Tn，用 `eth_call` 在块 N 上对上面 12 个候选地址逐个查 `balanceOf`，取**余额最大**的那个作为 H，记下该余额 `BAL_H`。若全部为 0，把该代币记为 `NO_HOLDER_FOUND` 并跳过步骤 3。

## 步骤 3：差分转账模拟（每个代币一次 `eth_simulateV1`，每个档位一次）

对每个代币、每个金额档位 X，发一次 `eth_simulateV1`：

```json
{"jsonrpc":"2.0","id":1,"method":"eth_simulateV1","params":[
  {"blockStateCalls":[{"calls":[
     {"from":"<H>","to":"<Tn>","value":"0x0","data":"<balanceOf(H)>"},
     {"from":"<H>","to":"<Tn>","value":"0x0","data":"<balanceOf(R)>"},
     {"from":"<H>","to":"<Tn>","value":"0x0","data":"<transfer(R,X)>"},
     {"from":"<H>","to":"<Tn>","value":"0x0","data":"<balanceOf(H)>"},
     {"from":"<H>","to":"<Tn>","value":"0x0","data":"<balanceOf(R)>"}
  ]}],
   "traceTransfers":true,"validation":false},
  "0x567af3d"]}
```

**硬性要求：`blockStateCalls` 只有一个元素；`calls` 恰好这 5 个、顺序不变；请求里不得出现 `stateOverrides` 或 `blockOverrides`（顶层与块层都不许）；锚点必须是字符串 `"0x567af3d"`，不得用 `"latest"`、`"pending"` 或别的块。**

金额档位，每个代币三档：
- `X_small = 1`
- `X_mid = 10**12`（即 `1000000000000`）
- `X_large = BAL_H // 2`（整数除）

若 `BAL_H < 2`，只跑 `X_small` 并标注 `BAL_TOO_SMALL`。

每次模拟都保存逐字请求与逐字响应为单独文件。然后从**响应真实字段**算出并记录：

| 记录项 | 怎么来 |
|---|---|
| `status` | `result[0].calls[2].status` |
| `h_before` / `h_after` | 第 1 个与第 4 个 call 的 `returnData` 按 uint256 解 |
| `r_before` / `r_after` | 第 2 个与第 5 个 call 的 `returnData` 按 uint256 解 |
| `h_delta` | `h_before - h_after`（可能为负，如实记） |
| `r_delta` | `r_after - r_before` |
| `exact_sender` | `h_delta == X` 的布尔值 |
| `exact_recipient` | `r_delta == X` 的布尔值 |
| `transfer_logs` | 第 3 个 call 的 `logs` 中 `address` 等于 Tn 且 `topics[0]` 等于标准 Transfer topic0 的条目数，以及其 `data` 解出的 value |
| `log_value_exact` | 该 value 是否等于 X（恰好一条日志时才有意义） |

## 步骤 4：transferFrom 档位（尽力而为）

对每个代币，先 `eth_call` 读 `allowance(H, R)`（块 N）。
- 若为 0 → 该代币的 transferFrom 档记为 `ALLOWANCE_UNAVAILABLE`，**不要用 `stateOverrides` 伪造授权额**，直接跳过。
- 若大于 0 → 取 `X = min(allowance, BAL_H, 10**12)`，按步骤 3 同样的五调用结构做一次，但第 3 个调用改为 `from` = R、`data` = `transferFrom(H, R, X)`。

# 交付物

新目录 `t1l-tax-sim-20261017/`，含：

```
REPORT.md
abi.py                                  <- 你的 ABI 编解码小工具
impl-0x3be8b97f.../request-getcode.json
impl-0x3be8b97f.../response-getcode.json
impl-0x3be8b97f.../runtime.hex
impl-0x3be8b97f.../runtime.asm
impl-0x3be8b97f.../delegatecall-scan.json
impl-0x3be8b97f.../selectors.json
holders.json                            <- 每个代币的 12 个候选余额与选中的 H
<Tn>/sim-<档位>-request.json
<Tn>/sim-<档位>-response.json
<Tn>/sim-<档位>-derived.json            <- 步骤 3 那张表的字段
<Tn>/transferfrom-<状态>.json
SHA256SUMS
```

`REPORT.md` 六节，中文：
1. **ANCHOR** —— 复述 N（十进制+十六进制）与 block hash，以及你从 `block-anchor.json` 读到的原值。
2. **T3 实现** —— `0x3be8b97f…` 的字节长度、sha256、keccak256、是否还有下层代理、全合约 `DELEGATECALL` 扫描结果、四个关键选择器是否存在及其跳转目标。
3. **持币方** —— 每个代币的 12 个候选余额（十进制），选中的 H 及其 `BAL_H`。
4. **差分结果** —— 一张大表：代币 / 档位 / X / status / h_before / h_after / h_delta / r_before / r_after / r_delta / exact_sender / exact_recipient / Transfer 日志条数 / 日志 value / log_value_exact。
5. **transferFrom** —— 每个代币的 allowance 值与该档结果或跳过原因。
6. **我没能确定的事** —— 逐条列出：失败的调用、解不出的 returnData、`NO_HOLDER_FOUND`、`BAL_TOO_SMALL`、`ALLOWANCE_UNAVAILABLE`、以及任何你觉得测量可能不可靠的地方。

# 约束

- 只创建 `t1l-tax-sim-20261017/` 下的文件。不得修改上一轮 `t1l-token-code-20261017/` 里的任何文件（可以读、可以复用 `disasm.py`）。不得运行任何写入性 git 命令。
- 只用 Python 3 标准库，不装任何包。keccak256 要自己实现或复用上一轮 `disasm.py` 里已有的实现 —— 若上一轮没有可用的 keccak，就自己写一个纯 Python 的 Keccak-256，并用已知测试向量验证：空字符串的 keccak256 是 `c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470`。**这个自检必须通过并打印出来**，否则所有 keccak 值都不可信。
- **不得发明任何数字。** 报告里每个数值都必须来自你保存的响应文件。
- **不得写判定性结论。** 不要出现"零税""无税""安全""可以使用"这类词。你的任务到"测量结果是多少"为止。
- 不要启动后台进程，不要等后台任务。前台串行跑完。

# 验证（输出到 stdout 末尾）

1. keccak 自检：空串 keccak256 必须等于 `c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470`，打印实际值。
2. `grep -c stateOverrides t1l-tax-sim-20261017/*/sim-*-request.json` —— 必须全为 0。
3. `grep -L '"0x567af3d"' t1l-tax-sim-20261017/*/sim-*-request.json` —— 必须无输出（每个请求都锚在该块）。
4. `shasum -a 256 -c t1l-tax-sim-20261017/SHA256SUMS | tail -3`
5. `git status --porcelain`
6. `wc -l t1l-tax-sim-20261017/REPORT.md`
