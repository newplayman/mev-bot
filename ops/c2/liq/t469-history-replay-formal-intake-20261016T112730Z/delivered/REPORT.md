# T459 历史候选 Calldata 重放与补证终结报告 (R2)

## 1. 执行结论与核心事实

本任务在 AMD 隔离新目录 `/data2/liq-history-calldata-replay-r2-20261016T104428Z` 中完全基于已验证的冻结源码与报价算法，对 T449 桥缺失中间 minOut 的两条真实候选进行了真实离线重放：

- **目标 1 (89990566:nodestate, 4腿)**：
  - **块 N 末状态 (Head State, 0x99d764aa...)**：完全 100% 逐字吻合原 journal 及 selected-events，字节数 **1572 字节**，SHA256 **`a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5`**，判定为 **BOUND**！
  - **块 N-1 父状态 (Parent State, 0x1c8d8c10...)**：生成字节数 1572 字节，SHA256 为 `7315e701be84423430c1e467b4b46fdc853b92c4d76ce3af02c524a20bebaef3` (SHA_MISMATCH)。
- **目标 2 (89991226:nodestate, 2腿)**：
  - **块 N 末状态 (Head State, 0xfa20481f...)**：完全 100% 逐字吻合原 journal 及 selected-events，字节数 **932 字节**，SHA256 **`f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269`**，判定为 **BOUND**！
  - **块 N-1 父状态 (Parent State, 0x1264484a...)**：生成字节数 932 字节，SHA256 为 `0ea0c8d32c79ece2b1112eac72bbb8566ebae5f6e8f79c9eb82fe2ce53443dea` (SHA_MISMATCH)。

经过 Python 桥 [bridge.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t449-calldata-bridge-agy-r2-20261016T101323Z/evidence-20261016T101323Z/bridge.py) (SHA: `d8566d32...`) 将本次重放得出的 4 个中间 minOut 注入后调用 `bridge.build(record)`，两条记录的校验均 100% 通过并全部转为 **BOUND**，无任何猜测或穷举凑哈希。

---

## 2. 状态口径判定与源码证据：为何 N 匹配而 N-1 不匹配

### 2.1 源码证据
原影子实机源码 `g2_live_shadow.rs` 的 `nodestate_main` / `ns_decide` 函数（行 406-433）明确展示其运行逻辑：
```rust
let hd = &h.head; let hash = hd.hash; // 收到节点 newHeads 推送的块 N 及其 blockHash
let rr = c.rpc.call("eth_getBlockReceipts", json!([ns::eip1898_hash(&hash)])); // 查块 N 的 receipts
let mut src = RpcSource::new(&c.rpc, ns::eip1898_hash(&hash)); // 请求锚绑定为块 N 的 blockHash
let (reads, st) = uv::refresh(&c.uni, &mut src, &to_read, &mut c.us.cache, &c.rcfg);
c.us.apply(&c.uni, &reads, &st, hd.number);
```
**证明事实**：nodestate 路径是在新块 N 被节点提交后，以块 N 的 `blockHash` 通过 EIP-1898 规范向本地节点读取执行该块内所有交易后的**最终状态**（末状态）。

### 2.2 存储槽变动与数值因果
- **目标 1 (Block 89990566)**：
  - 在块 89990566 中，池子 `0xee8d21c0e5aaa31269867db4e3c66a90c3d5951d` (V2) 发生了交易（dirty pool），其储备 slot 8：
    - N-1 父状态：`0x6ad1f32c0000000019ce8ce401639340153d00000000000000000013a528fbc1`
    - N 末状态：  `0x6ad1f5b30000000019ff0a7268d4fc15d74e0000000000000000001380a024a4`
  - 该交易拉大了价差，使得第 2 腿报价在 N 下输出 22702811088003974340，而在 N-1 下仅输出 22373698455341377859。在 N-1 下套利机会根本不成立且亏损（终输出小于输入），因而算出的 minOut 截然不同。
- **目标 2 (Block 89991226)**：
  - 在块 89991226 中，池子 `0x18ab375abb1891f998fb6e342613b339e8752486` (V3) 发生了交易（dirty pool），其 slot 0：
    - N-1 父状态：`0x000000000100010000fcf95f000000000000000000033d7ee2ac5474cc897120`
    - N 末状态：  `0x000000000100010000fcf93c000000000000000000033c0580f9625586b0c7a6`
  - 该交易在 N 块内拉大了价差，在 N 状态下最终腿输出 5802696674650357（产生毛利 17050417296710），而在 N-1 父状态下最终输出仅 5782974777379528（低于输入 5785646257353647，无利润）。

结论明确：原记录候选是在**块 N 末状态**下被搜索并报价生成的；在 **N-1 父状态** 下复现因状态锚不同、前序触发交易尚未发生，池子价差与储备不同，必然无法匹配原哈希。两条记录在 N 状态下均 **100% 逐字逐字节复现原 calldata**。

---

## 3. 补齐的 4 个中间 minOut 证据表

| 目标事件 | 腿序号 (leg_index) | 池子地址 / Venue | zero_for_one | 原 events 状态 | 补全的 prefix_out_wei | 补全的 min_out_wei (扣 10bps) |
|---|---|---|---|---|---|---|
| **89990566** | Leg 0 | `0xd78480cafef722d75519e13b9f516e5704d0d659` (V3) | True | null | `143573883975321885940` | **`143430310091346564055`** |
| **89990566** | Leg 1 | `0x153cd4cdaaa208c30cffa65a8ca168c72ea3f4df` (V3) | True | null | `15539722` | **`15524183`** |
| **89990566** | Leg 2 | `0xee8d21c0e5aaa31269867db4e3c66a90c3d5951d` (V2) | True | null | `22702811088003974340` | **`22680108276915970366`** |
| 89990566 | Leg 3 | `0x851d1b0342d2257a4172826b68221d2366c1c6b5` (V3) | False | 原件已存 | `6413487916835130` | `6407074428918295` |
| **89991226** | Leg 0 | `0xc619dec28a6c68dd2be8aeb62499059d1a138f09` (V2) | True | null | `14138202` | **`14124064`** |
| 89991226 | Leg 1 | `0x18ab375abb1891f998fb6e342613b339e8752486` (V3) | False | 原件已存 | `5802696674650357` | `5796893977975707` |

---

## 4. 双状态重放全量比对表

### 目标 1: 89990566:nodestate (amount_in: 6372425715466391)
- 预期目标 calldata SHA256: `a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5` (1572 字节)
- **N (head_state, 0x99d764aa...)**:
  - Calldata SHA256: `a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5`
  - 字节长度: 1572
  - 一致性: **100% MATCH (BOUND)**
  - 毛利润: 41062201368739 wei
- **N-1 (parent_state, 0x1c8d8c10...)**:
  - Calldata SHA256: `7315e701be84423430c1e467b4b46fdc853b92c4d76ce3af02c524a20bebaef3`
  - 字节长度: 1572
  - 一致性: SHA_MISMATCH (原因: pool 0xee8d21c0 处于触发前旧储备)

### 目标 2: 89991226:nodestate (amount_in: 5785646257353647)
- 预期目标 calldata SHA256: `f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269` (932 字节)
- **N (head_state, 0xfa20481f...)**:
  - Calldata SHA256: `f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269`
  - 字节长度: 932
  - 一致性: **100% MATCH (BOUND)**
  - 毛利润: 17050417296710 wei
- **N-1 (parent_state, 0x1264484a...)**:
  - Calldata SHA256: `0ea0c8d32c79ece2b1112eac72bbb8566ebae5f6e8f79c9eb82fe2ce53443dea`
  - 字节长度: 932
  - 一致性: SHA_MISMATCH (原因: pool 0x18ab375a 处于触发前旧 slot0，父状态无套利毛利)

---

## 5. 交付物哈希与输入校验清单

### 5.1 基础输入校验
- `deliver/g2-live-shadow-pkg-x86-replay-v31d-20261016T0945Z/SHA256SUMS`: `e0c3ac32366c35dc871096fe1bbe1816014b7ccb9ae34f4ce40fd3513fc33c09`
- `bin/g2-live-shadow`: `50e1cc7f4964f0aef14427e2490c2ed9d98fdbef4c4f6c73d777259910e40511`
- `universe.json`: `8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e`
- `evidence.jsonl`: `9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a`
- `layouts.json`: `a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832`
- `v2_fee_table.toml`: `5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65`
- `bridge.py`: `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`

### 5.2 审计记账统计
- 节点 URL: `http://127.0.0.1:8547` (家庭节点，只读)
- 节点前置检查: ChainId 4663, Syncing False, Head Age <= 1s
- 总逻辑 RPC 次数: 15 次 (自帽 <= 2000)
- 总交互流量: 194,191 字节 (约 189.6 KiB，自帽 <= 128 MiB)
- 请求间强制延迟: 350 ms (严格 <= 2.85 rps < 3 rps)
- 零外部 RPC、零 feed 开启、零私钥接触、零部署改动。
