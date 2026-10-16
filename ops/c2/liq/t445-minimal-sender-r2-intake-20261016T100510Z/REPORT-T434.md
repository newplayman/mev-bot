[DONE] T434

# T434 R2 最小 sender 交付报告

## 交付

从 T422 指定候选复制并形成独立候选：`candidate-20261016T093200Z/`。R2 运行时适配器、共享签名/提交原语和离线测试已经补齐；默认 CLI 为 readonly。R2 `candidate_digest` 为 `6625f3bcf09326db5d1b27b58efae7bd778cd8c8462a43b6f7068cf6e111da54`。

主要实现位于 `arb_runtime_adapter.py`、`sender_primitive.py` 和 `arb_candidate.py`。适配器读取并校验冻结 native v2 的完整 SHA 链，再由独立 `rh-arb-extension-ledger/v1` 绑定原账本、attempt history、累计花费、未决项、nonce 与尝试数。预算按批准 USD 日帽、已付和未结预留、R2 日帽/累计帽/余额底线及单次上限取最小值；未决成本只计一次，UTC 日切不清零累计额度，未知提交不释放预留。20 arb / 20 probe 计数保存在扩展账本并经重载恢复。

JSON-RPC adapter 只有只读方法、单路由、8000ms 超时、无 retry/fallback。生产签名走冻结 R2 `SubmitTransport` 与统一签名字典，正式提交包装器固定官方 HTTPS host、User-Agent 和 8000ms 单次提交；测试以注入 transport 替换为 `127.0.0.1` 假服务。真实文件签名器检查 regular file、0600、owner、SHA 与派生地址，并在证据复核、共享锁、nonce/预算校验和持久预留之后才构造。receipt closeout 校验交易身份/字段、规范区块、事件、余额和 nonce 变化及至少 15 次确认。异常只输出安全错误码/类型，不输出异常 repr、签名字节或 key。

证据 manifest 固定每份文件的 SHA、候选 digest 和必需字段；smoke、6h would、posthoc、审查与账本批准另外绑定 SHA 校验的原始来源文件及字段。USD 批准绑定价格来源原文件、价格值和时间。任意 bool 字典不能替代证据文件。缺实际证据时拒绝。README 已明确这不是实盘或部署完成，并列出缺少的配置、真实证据、扩展 schema 审批和批次授权。

## 验证记录

命令：`PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_arb_candidate test_t434_runtime_adapter`

- 结果：`Ran 30 tests ... OK`，退出码 `0`。
- 原始 stdout：`candidate-20261016T093200Z/test-run-t434-final-20261016T095841Z-evidence-sources/stdout.bin`，0 bytes。
- 原始 stderr：同目录 `stderr.bin`，5220 bytes，含 30 个测试名及 unittest 汇总。
- 原始退出码：同目录 `exit-code.txt`，内容 `0`。
- 静态解析：`python3 -B -c ... ast.parse ...` 输出 `AST_OK 5 files`。
- 默认 CLI 命令 `python3 -B arb_candidate.py` 输出 `INPUTS_REQUIRED`、`signer_read=false`、`production_lock_acquired=false`，stderr 空、退出码 0；原始记录在该测试目录的 `cli-evidence/default-readonly.*`。
- 完整合成文件包只读 CLI 到达 `pre_sign_readonly`，预算帽为 4e14 wei、最坏成本 2.6e14 wei，`signer_read=false`、`production_lock_acquired=false`；原始 stdout/stderr/rc 在 `cli-evidence/fixture-readonly.*`。该结果只验证判据路径，不是生产授权。
- T433 USD 帽反例按原件 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t433-minimal-sender-r1-intake-20261016T092751Z/USD-DAILY-CAP-COUNTEREXAMPLE.json` 核对：日帽 4e14、已花 3e14、新成本 2e14，测试确认拒绝；另覆盖未结预留、跨日累计、伪造/缺失证据、敏感异常、单次 loopback submit、receipt、未知后重启不重发。

最终测试日志、CLI 输出、修改文件窄 diff、候选文件与冻结输入的 SHA 清单见 OUT 根目录 `SHA256SUMS-final.txt`。窄 diff 为 `diff-r1-modified.patch`；新增适配器/签名原语/测试文件通过 SHA 清单逐项校验。

## 冻结边界与未完成前置

R2 复制中的 `base/r2_sender.py` SHA 为 `98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`，native、smoke、head gate、runtime 及审计 create-entrypoint 原件 SHA 均在 SHA 清单中核对。候选没有修改这些文件；SMOKE 冻结候选未触碰。

当前没有真实 on-chain smoke、6h would、USD-wei 批准、独立审阅、只读审阅、Level 1 资格/终审、生产 RPC/host 配置、生产 signer 引用或用户贴出的本批授权；测试里的文件与 key 都是合成数据。因此本单没有读取真实 key/生产账本、没有取生产锁、没有写生产账本或服务、没有真实签名/提交，也没有任何外连。所有测试服务只绑定 `127.0.0.1`；所有 `mkdtemp` 测试目录均留存于候选输出下。

冻结 native v2 只接受 create/smoke。本候选使用独立 companion schema 和 hash-linked import，不伪称 native v2 已有 arb stage。`LIMITATIONS.md` 记录 native v2 与 arb 扩展需协调迁移；扩展 genesis / 生产 arb 事件、生产锁账本写入和真钱提交均须未来用户授权及审查，当前任务未执行。生产 schema 建立还要求真实批准文件同时匹配 native ledger 与 attempt-history 原件 SHA。

## 变更范围

所有新写入均在获准 OUT：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t434-minimal-sender-r2-20261016T092930Z/evidence-20261016T092930Z/`。仓库 `git status --short` 显示仅 `?? evidence-20261016T092930Z/`；AGENTS、OUT 之外文件和 T422/R1 原件没有修改。

[NEED-APPROVAL] 未来真实 schema genesis / 生产账本事件 / signer 读取 / live submit 必须另有本批用户授权与全部文件前置；本轮仅交付代码和离线证据，未实施这些动作。
