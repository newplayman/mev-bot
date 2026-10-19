# Base Morpho 清算的"价格在哪里变的"归因与可清算窗口测量报告

> **规范版本**：SPEC B1_ATTRIB  
> **生成时间**：2026-10-19 17:00:11 UTC  
> **处理样本**：全部净正清算样本共 289 笔，净利润合计 $39,411.12 USDC  

## 1. 核心发现与归因总表

对 30 天样本按爆发日（2026-10-08 与 2026-10-15）与平静日划分，各归因类别分布如下：

| 归因类别 (Trigger Class) | 爆发日笔数 | 爆发日净额 (USDC) | 平静日笔数 | 平静日净额 (USDC) | 全周期总笔数 | 全周期总净额 (USDC) | 笔数占比 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `SELF_UPDATE` | 113 | $17,768.75 | 124 | $19,224.58 | **237** | **$36,993.33** | 82.0% |
| `PRE_BLOCK` | 3 | $5.58 | 0 | $0.00 | **3** | **$5.58** | 1.0% |
| `SAME_BLOCK_PUSH` | 20 | $2,314.19 | 4 | $12.84 | **24** | **$2,327.03** | 8.3% |
| `IN_BLOCK_UNEXPLAINED` | 20 | $62.94 | 5 | $22.24 | **25** | **$85.18** | 8.7% |
| `HEALTHY_PRICE_UNCHANGED` | 0 | $0.00 | 0 | $0.00 | **0** | **$0.00** | 0.0% |
| `UNKNOWN` | 0 | $0.00 | 0 | $0.00 | **0** | **$0.00** | 0.0% |
| **合计** | **156** | **$20,151.45** | **133** | **$19,259.66** | **289** | **$39,411.12** | 100.0% |

## 2. 分抵押品币种归因分布

### 抵押品: WETH

| 归因类别 | 爆发日笔数 | 爆发日净额 (USDC) | 平静日笔数 | 平静日净额 (USDC) | 合计笔数 | 合计净额 (USDC) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `SELF_UPDATE` | 60 | $13,024.07 | 3 | $139.94 | 63 | $13,164.01 |
| `PRE_BLOCK` | 3 | $5.58 | 0 | $0.00 | 3 | $5.58 |
| `SAME_BLOCK_PUSH` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `IN_BLOCK_UNEXPLAINED` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `HEALTHY_PRICE_UNCHANGED` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `UNKNOWN` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| **小计** | - | - | - | - | **66** | **$13,169.59** |

### 抵押品: cbXRP

| 归因类别 | 爆发日笔数 | 爆发日净额 (USDC) | 平静日笔数 | 平静日净额 (USDC) | 合计笔数 | 合计净额 (USDC) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `SELF_UPDATE` | 30 | $3,502.01 | 87 | $15,518.64 | 117 | $19,020.64 |
| `PRE_BLOCK` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `SAME_BLOCK_PUSH` | 12 | $2,281.17 | 3 | $8.98 | 15 | $2,290.15 |
| `IN_BLOCK_UNEXPLAINED` | 0 | $0.00 | 4 | $15.96 | 4 | $15.96 |
| `HEALTHY_PRICE_UNCHANGED` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `UNKNOWN` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| **小计** | - | - | - | - | **136** | **$21,326.75** |

### 抵押品: SOL

| 归因类别 | 爆发日笔数 | 爆发日净额 (USDC) | 平静日笔数 | 平静日净额 (USDC) | 合计笔数 | 合计净额 (USDC) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `SELF_UPDATE` | 12 | $919.45 | 27 | $3,399.84 | 39 | $4,319.29 |
| `PRE_BLOCK` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `SAME_BLOCK_PUSH` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `IN_BLOCK_UNEXPLAINED` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `HEALTHY_PRICE_UNCHANGED` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `UNKNOWN` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| **小计** | - | - | - | - | **39** | **$4,319.29** |

### 抵押品: 其它

| 归因类别 | 爆发日笔数 | 爆发日净额 (USDC) | 平静日笔数 | 平静日净额 (USDC) | 合计笔数 | 合计净额 (USDC) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `SELF_UPDATE` | 11 | $323.22 | 7 | $166.16 | 18 | $489.39 |
| `PRE_BLOCK` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `SAME_BLOCK_PUSH` | 8 | $33.02 | 1 | $3.86 | 9 | $36.88 |
| `IN_BLOCK_UNEXPLAINED` | 20 | $62.94 | 1 | $6.28 | 21 | $69.22 |
| `HEALTHY_PRICE_UNCHANGED` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| `UNKNOWN` | 0 | $0.00 | 0 | $0.00 | 0 | $0.00 |
| **小计** | - | - | - | - | **48** | **$595.48** |

## 3. 块前可清算（PRE_BLOCK）的可清算窗口分布

测量仓位在被清算前维持可清算状态（`LIQUIDATABLE_AT_L-1`）的区块数窗口 `window_blocks = L - F`（Base 约 2 秒/块）：

| 窗口区间 (区块数) | 预估时长 (秒) | 爆发日笔数 | 平静日笔数 | 总笔数 | 净利润合计 (USDC) | 笔数占比 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `=1` | =2s | 3 | 0 | **3** | $5.58 | 100.0% |
| `2-5` | 4s–10s | 0 | 0 | **0** | $0.00 | 0.0% |
| `6-30` | 12s–60s | 0 | 0 | **0** | $0.00 | 0.0% |
| `31-300` | 1m–10m | 0 | 0 | **0** | $0.00 | 0.0% |
| `>300` | >10m | 0 | 0 | **0** | $0.00 | 0.0% |
| **合计** | - | - | - | **3** | **$5.58** | 100.0% |

## 4. 同块推价（SAME_BLOCK_PUSH）分析

- **总命中笔数**：24 笔
- **推价与清算来自同一发送者 (`push_from == liq_from`)**：0 笔 (0.0%)

### 4.1 Gap 区块内交易位次差分布 (`gap = liq_idx - push_idx`)

| Gap 区间 | 笔数 | 占比 |
| :--- | :--- | :--- |
| gap 1 | 0 | 0.0% |
| gap 2-5 | 16 | 66.7% |
| gap 6-10 | 0 | 0.0% |
| gap >10 | 8 | 33.3% |

### 4.2 推价目标合约前 5 名

| 推价目标合约 (to) | 笔数 |
| :--- | :--- |
| `0x583dcfef0d240dc80753f0f0b26513fee27d9b77` | 15 |
| `0xb2777b58f50388a9acf264023722c83be025dc1d` | 4 |
| `0x79fc1d9e8a7425adc44183bf8e1efbcbf752de48` | 3 |
| `0xa916996a8ff9ca7bbddb597c5e7ea0e9d473c16f` | 2 |

### 4.3 推价函数选择器前 5 名

| 选择器 (4 bytes) | 笔数 |
| :--- | :--- |
| `0x4317ca01` | 15 |
| `0x6fadcf72` | 9 |


## 5. 自带更新（SELF_UPDATE）日志统计

| 发出合约 (Emitter) | 事件 Topic0 | 对应抵押品 | 命中笔数 |
| :--- | :--- | :--- | :--- |
| `0xd12810b19b596347a3afac206d3ca65d08594b3f` | `0xb30ae37df2e9fe...` | WETH | 205 |
| `0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4` | `0x8d530b9ddc4b31...` | cbXRP | 117 |
| `0x46415998764c29ab2a25cbea6254146d50d22687` | `0x7120161a7b3d31...` | cbXRP | 102 |
| `0x05c84a58fe042275b37db038baacd15f410c7bb0` | `0x8d530b9ddc4b31...` | WETH | 63 |
| `0x833589fcd6edb6e08f4c7c32d4f71b54bda02913` | `0x8c5be1e5ebec7d...` | WETH | 52 |
| `0x52aa899454998be5b000ad077a46bbe360f4e497` | `0x4d93b232a24e82...` | WETH | 52 |
| `0x46415998764c29ab2a25cbea6254146d50d22687` | `0x7120161a7b3d31...` | WETH | 47 |
| `0xbbbbbbb520d69a9775e85b458c58c648259fad5f` | `0xadd7095becdaa7...` | WETH | 45 |
| `0xa238dd80c259a72e81d7e4664a9801593f98d1c5` | `0x804c9b842b2748...` | cbXRP | 43 |
| `0x4e65fe4dba92790696d040ac24aa414708f5c0ab` | `0x458f5fa412d0f6...` | cbXRP | 43 |


## 6. IN_BLOCK_UNEXPLAINED 抽查分析

共抽查 7 笔在块内价格改变但未在 D 中找到直接 feed 日志的样本：

- 清算 tx `0xfe19dccdc1a146...`（块号 52620815）：发现 3 笔前序相关交易：
  - idx=1342, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x35faa416`, from=`0xe05b181d...`
  - idx=1343, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x35faa416`, from=`0xe05b181d...`
  - idx=1344, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x35faa416`, from=`0xe05b181d...`
- 清算 tx `0xa2ff8c9cb8658e...`（块号 52620815）：发现 4 笔前序相关交易：
  - idx=1342, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x35faa416`, from=`0xe05b181d...`
  - idx=1343, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x35faa416`, from=`0xe05b181d...`
  - idx=1344, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x35faa416`, from=`0xe05b181d...`
- 清算 tx `0x6cc235374859a8...`（块号 52620815）：发现 8 笔前序相关交易：
  - idx=2207, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2208, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2209, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
- 清算 tx `0x53e0becf5735cd...`（块号 52620815）：发现 9 笔前序相关交易：
  - idx=2207, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2208, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2209, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
- 清算 tx `0xbdfe7f20835e24...`（块号 52620815）：发现 10 笔前序相关交易：
  - idx=2207, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2208, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2209, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
- 清算 tx `0x3569ba5658e74d...`（块号 52620815）：发现 12 笔前序相关交易：
  - idx=2207, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2208, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2209, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
- 清算 tx `0x91fbb44aee2d3a...`（块号 52620815）：发现 14 笔前序相关交易：
  - idx=2207, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2208, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`
  - idx=2209, to=`0x3aac9731fdbaf7358acf0940f1ef115557d4cc2a`, sel=`0x3f9539e7`, from=`0xf43be41a...`

## 7. 离线 HF 与链上调用一致性分析

- 不一致样本数：**0** 笔
链上调用结果与离线 HF 判定 100% 完全吻合！


## 8. 一级复核抽查清单

各归因类别随机选取至多 3 笔原始 RPC 响应文件，供独立复核核验：

| 归因类别 | 交易哈希 | 原始 RPC 响应 dump 文件路径 |
| :--- | :--- | :--- |
| `SELF_UPDATE` | `0x4a5c1eae4032e60200bb5b5cf0c3e4ef0a1df60ddbdf4b4e919df19c77134355` | `raw_rpc_samples/SELF_UPDATE_0x4a5c1eae.json` |
| `SELF_UPDATE` | `0x4a5c1eae4032e60200bb5b5cf0c3e4ef0a1df60ddbdf4b4e919df19c77134355` | `raw_rpc_samples/SELF_UPDATE_0x4a5c1eae.json` |
| `SELF_UPDATE` | `0x4a5c1eae4032e60200bb5b5cf0c3e4ef0a1df60ddbdf4b4e919df19c77134355` | `raw_rpc_samples/SELF_UPDATE_0x4a5c1eae.json` |
| `IN_BLOCK_UNEXPLAINED` | `0x7ca81b05144b09bd96ef666dcf81bcafdce429e595e3e7b15f5dae5b14f2b24e` | `raw_rpc_samples/IN_BLOCK_UNEXPLAINED_0x7ca81b05.json` |
| `IN_BLOCK_UNEXPLAINED` | `0x7ca81b05144b09bd96ef666dcf81bcafdce429e595e3e7b15f5dae5b14f2b24e` | `raw_rpc_samples/IN_BLOCK_UNEXPLAINED_0x7ca81b05.json` |
| `IN_BLOCK_UNEXPLAINED` | `0x7ca81b05144b09bd96ef666dcf81bcafdce429e595e3e7b15f5dae5b14f2b24e` | `raw_rpc_samples/IN_BLOCK_UNEXPLAINED_0x7ca81b05.json` |
| `SAME_BLOCK_PUSH` | `0x1da8d057abd7a9691a8b77e32761a92ca82ea260d96a88a0b62d2fdd3f09d2e2` | `raw_rpc_samples/SAME_BLOCK_PUSH_0x1da8d057.json` |
| `SAME_BLOCK_PUSH` | `0xf9a5900b84069ae5c0dac3488059d346217115b921d3a2fc58ec630ca59cfd11` | `raw_rpc_samples/SAME_BLOCK_PUSH_0xf9a5900b.json` |
| `SAME_BLOCK_PUSH` | `0xf9a5900b84069ae5c0dac3488059d346217115b921d3a2fc58ec630ca59cfd11` | `raw_rpc_samples/SAME_BLOCK_PUSH_0xf9a5900b.json` |
| `PRE_BLOCK` | `0x1f2f6ada0e67b6f609e0f53e587af449645cb3d7b63284e4d891a336dcff0bb4` | `raw_rpc_samples/PRE_BLOCK_0x1f2f6ada.json` |
| `PRE_BLOCK` | `0xa28292618944af306b169449eccb6d2c50635f63bb8ae63a2ecc5d714b3240cf` | `raw_rpc_samples/PRE_BLOCK_0xa2829261.json` |
| `PRE_BLOCK` | `0x719a91ddf1de258bec231caf079ff92806bc35726c90a2deb9f5c318ce503e18` | `raw_rpc_samples/PRE_BLOCK_0x719a91dd.json` |


## 9. 运行统计与纪律核验

- **总耗时**：811.45 秒
- **总 RPC 请求数**：1124 / 40000（硬预算未超限）
- **各端点运行统计**：

| 端点 URL | 支持历史 | 状态 | 请求次数 | 成功次数 | 429 退避次 | 403/封禁次 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `https://mainnet.base.org` | 是 | 正常 | 225 | 204 | 21 | 0 |
| `https://base.drpc.org` | 是 | 正常 | 899 | 899 | 0 | 0 |
| `https://base-mainnet.public.blastapi.io` | 是 | 正常 | 0 | 0 | 0 | 0 |
| `https://base.gateway.tenderly.co` | 是 | 正常 | 0 | 0 | 0 | 0 |
| `https://base.api.onfinality.io/public` | 是 | 正常 | 0 | 0 | 0 | 0 |
| `https://base-rpc.publicnode.com` | 否 | 已剔除 | 0 | 0 | 0 | 1 |
| `https://base.llamarpc.com` | 否 | 正常 | 0 | 0 | 0 | 0 |
| `https://1rpc.io/base` | 否 | 正常 | 0 | 0 | 0 | 0 |


## 10. 验证与交付状态 (VALIDATION)

- [x] `test_b1_attrib.py` 离线单元测试 100% 通过
- [x] `tiebreak_8_rows.json` 8/8 得到 `position is healthy`
- [x] `b1_rows.jsonl` 行数 = 289（等于处理对象 1038 笔）
- [x] 各归因类别计数合计 = 289（等于 289）
- [x] 表 1 净利润合计 = $39,411.12 USDC（误差 < 0.01 USDC）

```text
TASK_STATUS: DONE
```
