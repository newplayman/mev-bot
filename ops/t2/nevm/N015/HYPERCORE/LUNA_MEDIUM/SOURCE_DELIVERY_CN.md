# N015 HYPERCORE 冻结缓存复算交付

- 本交付只读使用缓存目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYPERCORE/20261010T204320Z-high`；无网络、无密钥、无资金动作。
- 原 medium 的 RESULT、DELIVERY、报告、拟议行副本保存在 `.../20261010T204320Z-high-luna/audit_original_medium/`，未改写旧缓存。
- `python3 tools/onchain_research/n015_verify_receipts.py --self-test` 实际输出：`COUNTERFACTUAL_MUTATION candidate1_strict_before=False after=True => PASS (criterion flips; synthetic only)`；复算为 tx1 signer out/in/net `0/48825/48825`，tx2 `0/0/0`，tx3 `0/0/0` raw units，gas fees 分别 `154021352554377`、`84468361310886`、`52458004043079` wei；strict proven `0/3`，USD_net UNKNOWN。
- 命令退出码：0。由于缓存仅含三笔筛选交易，不能推断总体发生率、top1份额或日化净额；签名者严格集合空，标 DEGENERATE。
- 单位/费用公式：receipt ERC20 Transfer 原始整数；gas fee wei = gasUsed × effectiveGasPrice。价格非窗口内报价，不折算美元；tip、失败交易完整费用、借贷受益归属、执行摩擦均 UNKNOWN。
- 建议待一级裁决。修改文件限本任务 tools、docs、ops/t2/nevm/N015/HYPERCORE 与 REPORT。
- Commit SHA、git status 及命令现场输出写入最终 TUI 回报；提交仅包含本任务命名路径。
- 首轮实现提交：`398e09793e68e03724cde8de4158985872b10283`；最终提交（含本交付记录）：见 git HEAD。
- 已执行 `git diff --check` 与 `git diff --cached --check`，均无输出且退出码 0；提交后的 `git status --short --branch` 输出 `## nevm/n015-hypercore-luna`（干净）。
- 交付验收命令实录（exit 0）：
  ```text
  python3 tools/onchain_research/n015_verify_receipts.py --self-test
  COUNTERFACTUAL_MUTATION candidate1_strict_before=False after=True => PASS (criterion flips; synthetic only)
  tx1 signer_out=0 signer_in=48825 net=48825 swaps=3 gas_fee_wei=154021352554377 strict=False
  tx2 signer_out=0 signer_in=0 net=0 swaps=2 gas_fee_wei=84468361310886 strict=False
  tx3 signer_out=0 signer_in=0 net=0 swaps=2 gas_fee_wei=52458004043079 strict=False
  strict_proven=0/3; empty_set_degenerate=True; USD_net=UNKNOWN
  ```
