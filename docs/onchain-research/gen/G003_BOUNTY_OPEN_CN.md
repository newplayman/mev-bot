# G-003：Robinhood 链公开函数与预言机开盘行为审计报告

- 日期：2026-10-09 | 状态：DONE | 裁决：**INSUFFICIENT_EVIDENCE（证据不充分）**
- 覆盖分母与边界：仅审计 3 个合约函数与 1 个借贷预言机 feed；非全网穷尽，不可外推全网无 bounty。

## 1. 审计函数证据清单（Evidence Manifest）
| 函数与目标地址 | 选择器 | 静态字节码推断（未验证源码） | 采样交易哈希与收据观察 | 奖励语义判定 |
|---|---|---|---|---|
| `Staking.rebase`<br>`0xb078cc304a0b264c5f3680dc0488954accd02e87` | `0xaf14052c` | 无 caller 校验；增发 NET 至 Staking 池 | `0x924687e3d75f00ea4226ea60e679632b0818610f74e798ca68fc78a5b1b0fe7b`<br>块 84018568，无向 caller 转账 | UNKNOWN（样本无 Transfer 不排除内部/增发/其他分支奖励） |
| `Distributor.distribute`<br>`0x79e71f8a8a2912e40687a8820b2dc0fdd2f686b3` | `0xe4fc6b6d` | PC 0x605-0x634: `CALLER(0x33)`+`PUSH32(staking)`+`EQ(0x14)`+`JUMPI(0x57)`，失配触发 0x64c `REVERT` | 无外部采样（字节码强鉴权拦截外部调用） | RESTRICTED_ACCESS（仅限 Staking 合约，外部调用必回滚） |
| `TWAP.checkpoint`<br>`0x929631b33f4070d6f54477fba3fd27566567daca` | `0xc2c4c5c1` | 任何人可调用；写入价格环形缓冲区 | `0x7312cd22951a85bb19d9c18ef4adb3f3d04d4761ed26ae0d46e771f39043b1fe`<br>块 84051802，gasUsed 48490，无 Transfer | UNKNOWN（调用者垫付 gas；样本无直接 Transfer，源码未验证） |

## 2. 预言机开盘行为与交易场所覆盖界限
- **NVDA 预言机数据（`feed_nvda.jsonl`，120 轮，`0x379ec4f7c378f34a1b47e4f3cbebcbac3e8e9f15`）**：
  - 周末停牌跨度：54.89h（2026-10-05T00:00:42Z）与 52.07h（2026-09-28T00:00:23Z）；常规开盘单跳变 -0.59%。
  - **边界**：源更新时间戳（Feed update timing）不构成可交易优势（not tradable edge）；因缺乏外部同期真实撮合成交价，不做历史价差推算。
- **场所覆盖界限（Venue Coverage Limits）**：
  - **已实核合约**：Morpho Blue 借贷市场（`markets_rh.json`），仅将 NVDA 预言机作为抵押率参数，非 AMM 交易场所。
  - **未验证线索（Unverified Leads）**：Uniswap V2/V3/V4、Ramses 池及 Rialto Router（`0xc94135b63772b91d79d0a2daab2a8801f32359bd`）未在链上完整核验字节码依赖与白名单。

## 3. 总体裁决与改变判定的廉价测试
- **裁决**：**INSUFFICIENT_EVIDENCE**。当前仅核验 3 个函数与有限线索，未捕获 EVM trace，不可推论全网无公开 bounty 或无套利空间。
- **可改变判定的廉价测试**：
  1. 批量扫描近 10,000 区块内包含 Transfer 事件且接收者为 `tx.origin`/`caller` 的所有收据，快速筛查潜在公开有偿合约。
  2. 在美东 09:30:00 开盘窗口，并发获取外部 CEX 撮合盘口与 RH 链上 DEX 真实流动性报价，检验真实套利利差。
