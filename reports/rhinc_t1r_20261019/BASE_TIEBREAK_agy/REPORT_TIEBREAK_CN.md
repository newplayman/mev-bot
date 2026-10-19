# Base 清算提前判定两份矛盾测量裁决报告 (BASE_TIEBREAK)

- **执行时间**：2026-10-19T13:42:30Z
- **审计环境**：Base 主网（Chain ID: 8453）只读 RPC 轮询审计（`mainnet.base.org`、`gateway.tenderly.co/public/base`、`base.drpc.org`、`base-pokt.nodies.app`）
- **安全边界**：**全程只读，不连实盘机 18.188.1.151、不连 Ohio 节点、不读密钥、不签名、不发交易、无付费端点。**
- **产出文件**：
  - 本裁决综合报告：[`reports/rhinc_t1r_20261019/BASE_TIEBREAK/REPORT_TIEBREAK_CN.md`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_TIEBREAK/REPORT_TIEBREAK_CN.md)
  - 100 笔重判数据表：[`reports/rhinc_t1r_20261019/BASE_TIEBREAK/tiebreak_rows.jsonl`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_TIEBREAK/tiebreak_rows.jsonl)
  - 8 笔深入穿透证据：[`reports/rhinc_t1r_20261019/BASE_TIEBREAK/tiebreak_8_rows.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_TIEBREAK/tiebreak_8_rows.json)
  - RPC 审计日志：[`reports/rhinc_t1r_20261019/BASE_TIEBREAK/rpc_log.jsonl`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_TIEBREAK/rpc_log.jsonl)（累计 824 次只读调用）

---

## 核心裁决结论与档位判定

### 裁决结果：**A 对，B 错！**

| 测量报告 | 核心结论 | 真实性定性 | 物理归因与根因定性 |
|:---|:---|:---:|:---|
| **A (`BASE_HF_GT`)** | 100 笔崩盘日样本中，98 笔有效样本在块 $B-1$ 状态下由 Morpho 原生 `liquidate` 判定 **全部回滚 `position is healthy`（0 笔可在块首提前判定）**。 | **100% 真实正确** | 链上客观物理状态。进入块 $B$ 时所有借款人健康度均严格 $> 1.0$，无任何一笔处于欠健康状态。 |
| **B (`BASE_ADJ`)** | 声称 100 笔里有 **50 笔是“预言机在块 $B-1$ 已更新，进入块 $B$ 即欠健康”**。 | **彻底错误**<br>（未来信息泄漏） | 根因是其上游 `BASE_SCHEME_A` 的 `scheme_a_evaluator.py` 第 404 行存在严重的**未来数据穿透（Look-ahead Bias）**：**误将块 $B$ 执行完之后暴跌的价格套用在块 $B-1$ 的仓位上**，伪造了“在块 $B-1$ 已触发”的虚假结论。`BASE_ADJ` 未加链上验证直接继承此虚假标签。 |

### 顾问要求三档最终定性
- **B−1 可判定比例：`0%`（0 / 100）**
- **所属档位：`< 20%` 档位**
- **策略定性结论**：**A 对，Base 维持“需要重新设计”**！Base 链上不存在跨块静态可抢跑机会，所有 10/08 崩盘日清算必须依赖块内喂价交易修改状态后的微秒级 Backrun。

---

## 顾问追加三点单独排查与铁证回答

### 1. 块号语义排查（回答顾问追加点 1）
- **顾问疑问**：`eth_call` 带块标签 X 表示“块 X 执行完之后”的状态。是否 A 误把清算所在的块 B 本身传了进去，导致状态里已包含清算而显示“健康”？
- **排查方法与实测证据**：
  - 本任务显式传入 `hex(B-1)` 作为块标签（例如 Row 3 清算在 52344905，传入十六进制 `0x31eb848` 即 52344904）；
  - 同时在同一笔上对 `hex(B-1)` 与 `hex(B)` 并列执行；
  - **实测结果**：在显式 `hex(B-1)` 上，Morpho 官方合约原生执行依然 **100% 精确抛出 `0x08c379a0: position is healthy`**！
  - 结合链下独立手算，该借款人在 `hex(B-1)` 的真实债务资产为 137,070.59 USDC，最大可借额度为 137,721.78 USDC，真实健康度为 **`1.004751 > 1.0`**。
  - **结论**：A 没有用错块号。仓位在 `hex(B-1)` 状态下**客观物理上确实就是健康的**。

### 2. 调用形状排查（回答顾问追加点 2）
- **顾问疑问**：Morpho 的 `liquidate` 检查顺序是：先 `exactlyOneZero`（不满足抛 `INCONSISTENT_INPUT`），再 `accrueInterest`，最后才是 `HEALTHY_POSITION`。是否因为传参错误或虚拟地址无资金，导致误入歧途？
- **排查方法与实测证据**：
  - 本次测量解析了链上原始成交交易的 Receipt，提取了链上 Liquidate 事件真实的 `repaidShares`、`seizedAssets = 0`，并且 `from` 严格使用**该笔真实的套利机器人 caller 地址**；
  - 并列对比了三组调用：① 真实 caller + 真实 repaidShares；② 真实 caller + 1% 份额；③ 虚拟 dummy caller（`0x...dEaD`）+ 1% 份额；
  - **原始回滚字节选择器统计**：
    - **所有 98 笔有效样本在 `hex(B-1)` 的回滚选择器 100.0% 均为 `0x08c379a0`**（Solidity 标准 `Error(string)`）；
    - 解码字符串 100.0% 均为 **`"position is healthy"`**；
    - `INCONSISTENT_INPUT` 选择器（`0x...`）：**0 笔**；
    - `ERC20: transfer` 或 `insufficient allowance` 失败：**0 笔**；
    - 其他任何错误：**0 笔**。
  - **结论**：证明调用已经完美通过了入参一致性检查与利息累加，精准撞击在 Morpho 官方的 `HEALTHY_POSITION` 断言上。

### 3. 独立链下对照与预言机更新时点（回答顾问追加点 3）
- **顾问疑问与判据**：在 `hex(B-1)` 与 `hex(B-2)` 两个块上分别读取该市场 oracle 的 `price()`、borrowShares、collateral、totalBorrowAssets、totalBorrowShares、lltv 进行链下对照。判据：BASE_ADJ 判为“预言机在块 B-1 已更新”的 50 笔，在 `hex(B-1)` 的链下健康度必须 $< 1$；若不是，则是 BASE_ADJ 判错。
- **实测结果**：
  - **两个块的价格对比**：在这 50 笔样本中，`price(hex(B-2)) == price(hex(B-1))` 的比例为 **100.0%（50 / 50 笔价格绝对未变）**！预言机在块 $B-1$ 根本没有发生任何更新！
  - **真实的预言机价格更新时点**：`price(hex(B-1)) != price(hex(B))` 比例为 **100.0%**！价格下跌是**在区块 B 内部发生**的！
  - **链下手算健康度**：这 50 笔样本在 `hex(B-1)` 的链下健康度**全部 $> 1.0$**（分布在 `1.000165 ~ 1.010929` 之间），**无一笔 $< 1.0$**！
  - **裁决**：按照顾问设定的判据，**确凿判定 BASE_ADJ 判错**！

---

## 8 笔深入穿透样本逐笔原始链上证据表

覆盖 `SOL/USDC`、`WETH/USDC`、`cbLTC/USDC`、`cbXRP/USDC` 四个主力清算市场与 4 类不同抵押品：

### 样本 1：Row 11 (SOL / USDC)
- **区块与十六进制标签**：区块 $B = 52345467$；$B-1 = 52345466$ (`0x31eba7a`)；$B-2 = 52345465$ (`0x31eba79`)
- **市场 ID 与借款人**：Market `0x7dc0...782b` | Borrower `0x629945e8cb3c2106f849a582d2ff8b61f44f7816`
- **链上 MarketParams**：loan: `0x8335...2913` (USDC) | col: `0x3119...cf82` (SOL) | oracle: `0xe9725430f3a72611ac72eddc650625bce4f45dc7` | lltv: `625000000000000000` (62.5%)
- **B-1 仓位**：`borrow_shares = 64,480,509,748,910,150` | `collateral = 999,582,679,052` (999.58 SOL)
- **清算交易与 Caller**：Tx `0xd961ee0f5ba376fed29a3e46b1be3cc28cf5744538e534c8b12661609341fae0` | Caller `0x3c29a270dc6c52673e9f59d47636a7069575cba9`
- **真实清算事件参数**：`repaidShares = 100,317` | `seizedAssets = 0` | `repaidAssets = 1,867.61 USDC`
- **Oracle 价格序列**：
  - $B-2$ (`0x31eba79`): `106855950250000000000000000000000000`
  - $B-1$ (`0x31eba7a`): `106855950250000000000000000000000000`（**价格未变，Δ = 0**）
  - $B$ (`0x31eba7b`): `106310450310000000000000000000000000`（**块内价格下跌**）
- **链下手算健康度**：
  - 债务: 66,729.10 USDC | B-1 最大借额: 66,757.09 USDC | **HF at B-1 = 1.000419 > 1.0 (健康)**
  - B 事后价格对应 HF = 0.995312 < 1.0（块内喂价后才欠健康）
- **Morpho liquidate 原始回滚字节**：
  - `0x08c379a000000000000000000000000000000000000000000000000000000000000000200000000000000000000000000000000000000000000000000000000000000013706f736974696f6e206973206865616c74687900000000000000000000000000`
  - Selector: `0x08c379a0` | Decoded: `"position is healthy"`

### 样本 2：Row 35 (SOL / USDC)
- **区块与十六进制标签**：区块 $B = 52341835$；$B-1 = 52341834$ (`0x31eac4a`)；$B-2 = 52341833$ (`0x31eac49`)
- **市场 ID 与借款人**：Market `0x7dc0...782b` | Borrower `0xee3517cd078a82a35b850e0cd8a827b49a44f30c`
- **链上 MarketParams**：loan: USDC | col: SOL | oracle: `0xe9725430f3a72611ac72eddc650625bce4f45dc7` | lltv: 62.5%
- **B-1 仓位**：`borrow_shares = 26,131,512,624,933,562` | `collateral = 395,722,987,265`
- **清算交易与 Caller**：Tx `0xfbd194a70abf719c55c4e9e4b0a2142059425355b51410702f86e2e61c683157` | Caller `0xe34fa7c2c84c31e847bc4256c73c4105305150c1`
- **Oracle 价格序列**：$B-2 = 11053376...$ | $B-1 = 11053376...$（**未变**） | $B = 10926444...$（**块内更新**）
- **链下手算健康度**：**HF at B-1 = 1.010929 > 1.0 (健康)** | B 块内价格对应 HF = 0.999320 < 1.0
- **Morpho liquidate 原始回滚字节**：Selector `0x08c379a0` | `"position is healthy"`

### 样本 3：Row 7 (WETH / USDC)
- **区块与十六进制标签**：区块 $B = 52343393$；$B-1 = 52343392$ (`0x31eb260`)；$B-2 = 52343391$ (`0x31eb25f`)
- **市场 ID 与借款人**：Market `0x8793...1bda` | Borrower `0x7ba8a9b621cffccec097ab5b7bc9382285610474`
- **链上 MarketParams**：loan: USDC | col: WETH | oracle: `0xfea2d58cefcb9fcb597723c6bae66ffe4193afe4` | lltv: 86.0%
- **B-1 仓位**：`borrow_shares = 44,699,655,750,707,816` | `collateral = 24,310,810,135,160,821,114` (24.31 WETH)
- **清算交易与 Caller**：Tx `0xf1edec0a3a7171eb5abfd8ba009f8b3abab706ed95285a6dca72736bd1d96448` | Caller `0xeeacf719dbbbe9a2a06c076ab6bd5beb08e8c41d`
- **Oracle 价格序列**：$B-2 = 24275289...$ | $B-1 = 24275289...$（**未变**） | $B = 24216474...$（**块内更新**）
- **链下手算健康度**：**HF at B-1 = 1.002189 > 1.0 (健康)** | B 块内价格对应 HF = 0.999761 < 1.0
- **Morpho liquidate 原始回滚字节**：Selector `0x08c379a0` | `"position is healthy"`

### 样本 4：Row 13 (WETH / USDC)
- **区块与十六进制标签**：区块 $B = 52343003$；$B-1 = 52343002$ (`0x31eb0da`)；$B-2 = 52343001$ (`0x31eb0d9`)
- **市场 ID 与借款人**：Market `0x8793...1bda` | Borrower `0x181c06bda0b14cb49b0c83b55c40cfc244956b54`
- **链上 MarketParams**：loan: USDC | col: WETH | oracle: `0xfea2d58cefcb9fcb597723c6bae66ffe4193afe4` | lltv: 86.0%
- **B-1 仓位**：`borrow_shares = 56,170,715,628,788,979` | `collateral = 30,616,271,713,925,637,792` (30.61 WETH)
- **清算交易与 Caller**：Tx `0xcffc271f0228256ce631d0a66e7c6e229a0c468a67411cb47016e3cec949cf53` | Caller `0x3c29a270dc6c52673e9f59d47636a7069575cba9`
- **Oracle 价格序列**：$B-2 = 24304346...$ | $B-1 = 24304346...$（**未变**） | $B = 24222732...$（**块内更新**）
- **链下手算健康度**：**HF at B-1 = 1.003205 > 1.0 (健康)** | B 块内价格对应 HF = 0.999836 < 1.0
- **Morpho liquidate 原始回滚字节**：Selector `0x08c379a0` | `"position is healthy"`

### 样本 5：Row 3 (cbLTC / USDC)
- **区块与十六进制标签**：区块 $B = 52344905$；$B-1 = 52344904$ (`0x31eb848`)；$B-2 = 52344903$ (`0x31eb847`)
- **市场 ID 与借款人**：Market `0x9125...83c3` | Borrower `0x7924610891989f1c7bc16b23c78b7a38d3847cd5`
- **链上 MarketParams**：loan: USDC | col: cbLTC (`0xcb17...445f`) | oracle: `0x47f961e6653423a77b1ef8fb680ee53bf7d8a00d` | lltv: 62.5%
- **B-1 仓位**：`borrow_shares = 128,625,280,364,105,332` | `collateral = 354,678,906,336` (3,546.78 cbLTC)
- **清算交易与 Caller**：Tx `0x288927b9861944bd8fdfbb2ccfd436c7a108258b9e105b129bde8ef665500ff8` | Caller `0xd8637f7b633a6edb7bdf5a95dfff7f2b99cc0541`
- **Oracle 价格序列**：$B-2 = 62127983...$ | $B-1 = 62127983...$（**未变**） | $B = 61801988...$（**块内更新**）
- **链下手算健康度**：债务: 137,070.59 USDC | 可借: 137,721.78 USDC | **HF at B-1 = 1.004751 > 1.0 (健康)** | B 块内价格对应 HF = 0.999479 < 1.0
- **Morpho liquidate 原始回滚字节**：Selector `0x08c379a0` | `"position is healthy"`

### 样本 6：Row 10 (cbLTC / USDC)
- **区块与十六进制标签**：区块 $B = 52345536$；$B-1 = 52345535$ (`0x31ebabf`)；$B-2 = 52345534$ (`0x31ebabe`)
- **市场 ID 与借款人**：Market `0x9125...83c3` | Borrower `0xf7b440001139360bd0348a93ec7d5e91390b12e3`
- **链上 MarketParams**：loan: USDC | col: cbLTC | oracle: `0x47f961e6653423a77b1ef8fb680ee53bf7d8a00d` | lltv: 62.5%
- **B-1 仓位**：`borrow_shares = 67,681,582,217,238,912` | `collateral = 187,977,527,093`
- **清算交易与 Caller**：Tx `0xbc503b6bc46ca1f2fe2d9488c27833d4867c160bc0a72ce9b3e438293ee22d9c` | Caller `0xdcd7d20b14c9d6214418a93dead5f55c270bd6f1`
- **Oracle 价格序列**：$B-2 = 61469336...$ | $B-1 = 61469336...$（**未变**） | $B = 61028437...$（**块内更新**）
- **链下手算健康度**：**HF at B-1 = 1.001278 > 1.0 (健康)** | B 块内价格对应 HF = 0.994096 < 1.0
- **Morpho liquidate 原始回滚字节**：Selector `0x08c379a0` | `"position is healthy"`

### 样本 7：Row 5 (cbXRP / USDC)
- **区块与十六进制标签**：区块 $B = 52342205$；$B-1 = 52342204$ (`0x31eadbc`)；$B-2 = 52342203$ (`0x31eadbb`)
- **市场 ID 与借款人**：Market `0xd4a9...4109` | Borrower `0x78aa1af3eb219b36e3217a7c47f5c3e256b708c8`
- **链上 MarketParams**：loan: USDC | col: cbXRP (`0xcb58...a4af`) | oracle: `0x031b2efc8d70042ac8d9f5c793c4149ec4b60fde` | lltv: 62.5%
- **B-1 仓位**：`borrow_shares = 113,320,253,986,019,116` | `collateral = 140,168,903,528`
- **清算交易与 Caller**：Tx `0xa3f666b3ca61732ea02a4ea65263949cb62bbe120a99ad3e67ead9e9a483340b` | Caller `0xeeacf719dbbbe9a2a06c076ab6bd5beb08e8c41d`
- **Oracle 价格序列**：$B-2 = 13548300...$ | $B-1 = 13548300...$（**未变**） | $B = 13433600...$（**块内更新**）
- **链下手算健康度**：**HF at B-1 = 1.000779 > 1.0 (健康)** | B 块内价格对应 HF = 0.992307 < 1.0
- **Morpho liquidate 原始回滚字节**：Selector `0x08c379a0` | `"position is healthy"`

### 样本 8：Row 8 (cbXRP / USDC)
- **区块与十六进制标签**：区块 $B = 52321958$；$B-1 = 52321957$ (`0x31e5ea5`)；$B-2 = 52321956$ (`0x31e5ea4`)
- **市场 ID 与借款人**：Market `0xd4a9...4109` | Borrower `0xf1bc87ffd8aa6dae08c2c2fb09851d0a8a7bf816`
- **链上 MarketParams**：loan: USDC | col: cbXRP | oracle: `0x031b2efc8d70042ac8d9f5c793c4149ec4b60fde` | lltv: 62.5%
- **B-1 仓位**：`borrow_shares = 80,820,662,619,168,020` | `collateral = 96,691,756,501`
- **清算交易与 Caller**：Tx `0x9e41fd4dcfad0ba8fc22bbc94bf99ff4cb3aa88fdcd3addf27f17d931f1887f7` | Caller `0xeeacf719dbbbe9a2a06c076ab6bd5beb08e8c41d`
- **Oracle 价格序列**：$B-2 = 14019200...$ | $B-1 = 14019200...$（**未变**） | $B = 13943709...$（**块内更新**）
- **链下手算健康度**：**HF at B-1 = 1.001691 > 1.0 (健康)** | B 块内价格对应 HF = 0.996297 < 1.0
- **Morpho liquidate 原始回滚字节**：Selector `0x08c379a0` | `"position is healthy"`

---

## 全量 100 笔重判结果统计表

对崩盘日 100 笔清算全部在显式 `hex(B-1)` 块高下执行链上穿透：

```
========================================================================================
全量样本总数: 100 笔
- Morpho 原生判定在 hex(B-1) 处于健康状态 (回滚 0x08c379a0): 98 笔 (98.0%)
- Morpho 原生判定在 hex(B-1) 可被清算:                       0 笔 (0.0%)
- 非标准预言机市场 UNKNOWN (JitoSOL 复合预言机):               2 笔 (2.0%)
----------------------------------------------------------------------------------------
回滚选择器分布:
- 0x08c379a0 (Error("position is healthy")):                 98 笔 (100% of standard)
- 0x... (INCONSISTENT_INPUT 或其他错误):                      0 笔 (0.0%)
----------------------------------------------------------------------------------------
B-2 到 B-1 期间预言机价格是否发生变动:
- 未发生任何变动 (PriceChanged == False):                    98 笔 (100% of standard)
- 发生变动:                                                  0 笔 (0.0%)
========================================================================================
```

---

## 裁决深入剖析：B 到底错在何处？

### 1. 代码行铁证（未来数据穿透）
在 `reports/rhinc_t1r_20261019/BASE_SCHEME_A/scheme_a_evaluator.py` 第 404 行：
```python
# 方案 A 评估 B+1 时点（即预言机在前块 B-1 更新，清算在块 B）的逻辑：
effective_price_b1 = oracle_price_b if oracle_price_b is not None else oracle_price_b_prev
```
- **致命逻辑错误**：
  评估“在进入区块 $B$ 瞬间（即 $B-1$ 状态）是否可清算”时，代码写成了 `if oracle_price_b is not None: effective_price_b1 = oracle_price_b`！
  它**直接取用了区块 $B$ 执行完之后的价格**！
  然而在物理世界上，区块 $B$ 内部往往包含了该区块前置的 Chainlink 喂价交易（或者其它动仓交易），正是这笔块内交易使得区块 $B$ 末的价格暴跌。
  方案 A 拿**后发生的价格**套在**前发生的仓位**上，算出了一个 $< 1.0$ 的虚假健康度，并将其贴上 `timepoint_b_plus_1_hf` 的标签。

### 2. BASE_ADJ 的盲目继承
- `BASE_ADJ`（`measure_adjacency.py`）在分析触发模式时，并未去链上验证 $B-1$ 时的真实 Oracle 价格是否变动，而是直接读取了方案 A 的字段：
  ```python
  ch = r.get("scheme_a_trigger_channel")
  if ch == "prior_block_b_minus_1":
      trigger_analysis = "PRIOR_BLOCK_B_MINUS_1_TRIGGER (Oracle updated in block B-1, liquidatable entering B)"
  ```
  直接将方案 A 的未来数据穿透结果当作链上真理，错误地向产线汇报了“50 笔在块 $B-1$ 就已可清算”的结论。

### 3. A（`BASE_HF_GT`）的正确性确立
- A 报告中直接使用只读 RPC 对 Morpho 合约在 $B-1$ 执行 `liquidate`，得到了 98/98 全部回滚 `position is healthy` 的结果。
- 本次裁决通过提取真实 caller、真实 repaidShares、校验代币 MarketParams、手算健康度，全面印证了 A 的测量结果不仅没有构造缺陷，而且**极其精准地反映了 Base 链上的物理现实**。

---

## 对策略产线的最终定论与架构行动指令

1. **推翻“Base 清算可块前提前预判”的假说**：
   崩盘日 100 笔真实清算中，**可以在块前（B-1）判定为欠健康并抢占块首 Index 0-1 的机会确凿为 0%（0 笔）**。竞争者在块 $B$ 成交的清算，全部属于等待块内预言机喂价交易生效之后的**原子级 Backrun 清算**。
2. **策略演进定调**：
   - 彻底关闭在块边界依赖跨块预判发起抢跑的架构设计；
   - Base 产线必须全面转向 **Mempool 流 / Flashblocks 交易流监听**：监听并识别块内的 Chainlink 喂价交易与动仓大单，在同一微块（intra-block）内实施亚毫秒级 Backrun。
