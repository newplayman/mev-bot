[ESCALATE] T435 T432三修根复现通过，先收离线组件；T436非作者high已实际起8123。自然样本0，不填通过率。

- R2源码 f304305802cebd02181b0f72c140d993accc62475b2b93077c2917ede7e14db2，80清单SHA全核0差，20新tests+原14tests根复跑exit0。
- 根反例全部翻转：minProfit2e13→只读副本1，仅该32字节word变、原输入不变；3成功3UNK主分母6/主通过率50%；3成功保持n3/100%，不加n5硬门槛；0分母UNKNOWN。
- 真实旧日志7105行/0would/0RPC/n0；真实利润事件/通过率UNKNOWN，不构成70%前置。候选469行含ABI/RPC/报表，约50行是原规格核心建议而非验收行数硬线。
- 输入依赖仍在：显式unsigned calldata可重放；只有重建字段的分支即使字段齐也缺frozen_encoder_module，尚未桥接冻结Rust编码器。不能用模型编造缺失腿minOut等。待v31d真实would输入后按实际字段对接；若需生产者补字段交T1J定，不自行改v31d/v31e。
- 独审额外核实：eth_call空0x与历史无code的歧义、是否绑定历史runtime/部署块、事件与RPC错误上下文；该问题根mock已交审，未说成实际链上观测。
- gemini-3.8-flash/high/档1第1次actual8123，spec SHA 18600d0dd7cfeb761d4b9251c1a6a4da120260f199b28ffb173303d61ae1b985，ROOT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t436-posthoc-lite-independent-20261016T093507Z/evidence-20261016T093507Z；20min+退出守护齐，只审不写实现，0RPC/外连/key/签发。
- 原件/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t435-posthoc-lite-r2-intake-20261016T093412Z。
