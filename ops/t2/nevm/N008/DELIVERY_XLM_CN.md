# N008 XLM 上界判关独立核算交付

## 1. 版本与 Git 状态
- **Git 提交 SHA**：`5e28c0b1de12b7da8626bc998bb6349da0259539` | 分支：`nevm/n008-xlm`
- **Git 状态**：工作区干净（working tree clean）
- **裁决状态**：`UPPER_BOUND_CLOSE`（上界 $8.23/天 < $100/天，执行上界判关）

## 2. 核心核算数据（24-PSU 分层展开，无负腿扣减，无失败费扣减）
- **时间窗口**：2026-10-08T16:53:47Z..2026-10-09T16:53:47Z（17,281 账本）
- **价格基准**：Binance 23h 窗口内真 VWAP = $0.19212594 (SHA: 994eacd558c3...)
- **同资产套利上界 (Frame 1)**：57 笔操作（含 3 笔自付 + 43 笔赞助 + 11 笔其他）
  - 样本正向变动观测和：$0.01142689 USD（未定价资产 5 笔按 0 计）
  - π 分层日化展开上界：**$8.227469 USD/天**（距 $100 门槛差值 -91.77 USD/天）
- **广义交易集 (Frame 2)**：492 笔，受普通单向兑换膨胀至 $1,093,159.08/天（非套利）
- **覆盖与缺失**：Effects 完整缓存 3 笔，操作级未翻页 54 笔标 UNKNOWN，零 PSU 19 个

## 3. 产物与复核命令
- **外部数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/n008_upper_20261009T195845Z`
- **逐笔账本**：`pertx_intdeltas.jsonl` | **汇总**：`summary.json` | **提议行**：`XLM-row.json`
- **复核测试**：
```bash
python3 tools/onchain_research/nevm_xlm_upper_n008.py --verify-samples
```
