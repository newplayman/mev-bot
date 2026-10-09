# N009 XLM 循环候选上界独立核算交付

## 1. 版本与 Git 状态
- **Git 提交 SHA**：`e9a820a60e93ad82e0183243d0c2d3b21300bed7` | 分支：`nevm/n009-xlm`
- **Git 状态**：代码跟踪干净 (tracked clean)
- **裁决状态**：`UPPER_BOUND_CLOSE`（上界 $8.23/天 < $100/天，N010 标记低成本待命）

## 2. 核心核算数据（N009 纠正循环定义，无单向交易膨胀）
- **时间窗口**：2026-10-08T16:53:47Z..2026-10-09T16:53:47Z (Ledgers 64838529..64855809)
- **价格基准**：Binance 23h 窗口内真 VWAP = $0.19212594 (SHA: `994eacd558c3a735...`)
- **包络 1（严格已证实）**：3 笔认证操作，观测 $0.00004559，展开 **$0.032826 USD/天**
- **包络 2（签名者自付）**：15 笔操作（5 笔未定价），观测 $0.00026215，展开 **$0.188797 USD/天**
- **包络 3（宽松候选上界）**：57 笔循环候选（含 42 笔赞助及 54 笔未补齐 effects 交易）
  - 样本净正变动观测和：**$0.01142689 USD**（未定价 5 笔按 0 计）
  - π 分层日化展开上界：**$8.227469 USD/天**（距 $100 门槛差值 -91.772531 USD/天）
- **覆盖与缺失**：Effects 完整证实 3 笔，操作级未翻页 54 笔标 UNKNOWN，零 PSU 9 个

## 3. 产物与复核命令
- **外部数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/n009_cycle_upper_20261009T201500Z`
- **逐笔账本**：`pertx_intdeltas.jsonl` | **汇总**：`summary.json` | **提议行**：`XLM-row.json`
- **复核测试**：
```bash
python3 tools/onchain_research/nevm_xlm_cycle_upper_n009.py --verify-samples
```
