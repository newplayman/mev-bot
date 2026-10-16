[ESCALATE] T426已实际派修；T427 UNKNOWN终态存在冻结账本schema缺口，须一级裁，生产账本未写。

- T426 codex gpt-6-luna xhigh/档2第1次，实际PID84723，20min/退出守护齐；spec /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T426-SMOKE-CHECKSUM-KEYREAD-LUNA-XHIGH-20261016T091209Z.md，SHA 207e49d5bc430fa7ada37fba560b46a30d17ecd4a3b5e598a858354a9572b6b7；只修签名前地址checksum、key_read真实状态与安全TypeError诊断+负例，native_wei/rebuild/r2_sender/费用帽不动。
- T427只读拷实际ledger5行，seq3 reserve+seq4 unknown原件与hash链全核。既有 NativeWeiLedger 仅接受settle/unknown，没有不消耗nonce的撤销终态；unknown标记全局sticky。
- 冻结代码离线反例：补settle fee=0后next_nonce从319变320，unknown仍true。真实链nonce319，故这样补记会账实不符且仍永久BLOCKED。仅追加unknown terminal=true也被现解析忽略。不能照此补写生产。
- 提案 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t427-smoke-unknown-terminal-review-20261016T091240Z/TERMINAL-PROPOSAL.json：只取消已证未submit的reserve、nonce留319、费用0、历史seq3/4不改、累计70145101650000保留；现schema不能表达。请一级裁是否另批native_wei最窄解析/事件增量或指定已审机制；本线不越checksum范围改账本代码，不自行清账/释放。
- 新版本自闸链按独审→18键→readonly→终审；T273不据此自动再发；proof10/17 00Z到期重做。批量NOT_READY/v31d等T1J不变。
