# G-003 执行器复盘报告（Worker Report）

- **任务编号**：G-003 | 分支：`gen/g003-bounty-fix` | 证据状态：**局部/非穷尽证据（PARTIAL / NON-EXHAUSTIVE EVIDENCE）**
- **总体裁决**：**INSUFFICIENT_EVIDENCE**（未捕获 EVM trace；分母仅为 3 个被审函数与 1 个借贷预言机 feed，不可外推全网）。
- **安全与环境**：只读 HTTP（RPC ≤0.2 rps Pocket 归档节点）；无私钥/无发交易/无 WS。临时与保留数据目录：`gen/g003/fix1`。

## 1. 核心执行命令与原始证据保存清单
- **单元测试执行（保留样本不自删）**：
  `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tools/onchain_research/gen_g003_test.py 2>&1 | tee "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g003/fix1/gen_g003_test.stdout"`（结果：4 tests OK）。
- **静态分析与 Feed CLI 执行**：
  `PYTHONDONTWRITEBYTECODE=1 python3 tools/onchain_research/gen_g003_audit.py "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g003" "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw/feed_nvda.jsonl" | tee "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g003/fix1/gen_g003_audit.stdout"`。

## 2. 紧凑证据核验清单（Full Addresses & Tx Hashes Manifest）
| 目标合约 / 协议 | 完整链上地址 | 目标函数 / 权限 | 链上证据原始文件与命令 | 观察事实与推断边界 |
|---|---|---|---|---|
| NET Staking | `0xb078cc304a0b264c5f3680dc0488954accd02e87` | `rebase()` (`0xaf14052c`) | `rebase_tx_detail.json`<br>Tx: `0x924687e3d75f00ea4226ea60e679632b0818610f74e798ca68fc78a5b1b0fe7b` | 块 84018568；收据中无转账给 caller；未反编译全量源码，通用语义归为 UNKNOWN |
| Distributor | `0x79e71f8a8a2912e40687a8820b2dc0fdd2f686b3` | `distribute()` (`0xe4fc6b6d`) | `distributor_code.json`<br>字节码 PC `0x605-0x634` 校验 | 包含 `CALLER` 与 Staking 地址匹配校验；失配走 0x64c `REVERT`；外部调用受限 |
| TWAP Oracle | `0x929631b33f4070d6f54477fba3fd27566567daca` | `checkpoint()` (`0xc2c4c5c1`) | `tx_samples.json`<br>Tx: `0x7312cd22951a85bb19d9c18ef4adb3f3d04d4761ed26ae0d46e771f39043b1fe` | 块 84051802；caller 消耗 48,490 gas 更新缓冲区，收据 Transfer 数量为 0；通用语义 UNKNOWN |
| NVDA Feed | `0x379ec4f7c378f34a1b47e4f3cbebcbac3e8e9f15` | `feed_nvda.jsonl` (120 轮) | 包含 54.89h 与 52.07h 周末停牌跨度 | 仅作为 Morpho 借贷抵押品预言机（`markets_rh.json`），非撮合场所；Feed timing 绝非可交易优势 |
| Rialto / DEX | `0xc94135b63772b91d79d0a2daab2a8801f32359bd` | 未审计 DEX 路由与池子 | 标记为未验证线索（Unverified Leads） | 未在链上完整获取字节码并验证白名单与预言机机制，严禁做全网断言 |

## 3. 后续验证工作建议
- 避免绝对化不存在断言，保持局部覆盖边界（3/N 合约，1 预言机参数）。
- 最廉价推翻判定的下一步：批量拉取全链近期带有 caller 资金返还的事件日志，并在美股开盘真实捕获 CEX 与 DEX 现货滑点。
