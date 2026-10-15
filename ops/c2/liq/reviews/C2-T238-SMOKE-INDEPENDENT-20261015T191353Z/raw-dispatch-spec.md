# T045 第二轮非作者独审（一级派 sonnet，20261015T190153Z）——A 类资金路径，只审不改

## 候选（逐字核对，不符即 REJECT）
- 作者交付目录 CAND="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t045-f1f2f5-luna-20261015T181400Z/evidence-20261015T181400Z/candidate"
- 清单 SOURCE-MANIFEST-T045-FINAL.json SHA256 = 6462c8078f7eb1c8b2af2d297ffbbf85d31cebe18458bbbc431ab4730fa40788（309 项）
- early_smoke.py = 639e8a69a88d790d60d3bbf64c33fb50f9e24afb8e0b5c235b24c3c98ac5cbef（修前 46a7201d261bf9ad…）
- native_wei.py = ec0864d7da9932dd7d02539259daafbc45b7ac4acac647e133732894021fb0b2（修前 78646f76bdc9127d…）
- native_ledger_rebuild.py = 8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8（F3：必须未改）
- 作者自述/补丁/审计：同级目录 ../REPORT-T238.md、../diff-*.patch、../RUN-AUDIT-T238.json、../CONFIG-DELTA-T238.json、../cli-no-qualification-run1/
- 第一轮独审原件（含 21 条反例测试，可复用）：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t045-nonauthor-high-r1-20261015T175434Z/evidence-20261015T175434Z-sonnet-20261015T180342Z

## 必审项
1. 重算 309 项全部 SHA 对清单；核 early-smoke-config.json / runtime-config.json 内 pin 已同步到新 SHA。
2. **F1 正向路径必须用真实 CLI 证明**（禁止 _test_bootstrap 或任何测试注入）：把 CAND 复制到 OUT 下，用与 RUN-AUDIT-T238.json 中 argv 同形的 `python3 early_smoke.py --mode readonly ...` 子进程调用；RPC 指向你在 127.0.0.1 自起的只读桩（返回 fixture：链上 latest==pending==本地账本 next_nonce，哈希链完整），bootstrap-evidence/ 内**不放** daily-bootstrap-proof.json 与 daily-rebuild-input.json。期望：穿过 proof 闸（不得出现 DAILY_REBUILD_PROOF_OR_INPUT_MISSING_UNKNOWN），停在后续闸。反例：账本与链上不一致时必须要求 proof 并拒绝。若 CLI 无法在不改源码的前提下指向本地桩，记为 finding（"真实 CLI 正向路径离线不可证"），并写清需要哪种只读实盘机演练来补证。
3. **F2**：native_wei.py 原 :196 处已改回严格 `==`；readonly 预览与 live 用同一判据；反例 proof 覆盖 321、链上 320 → readonly 与 live 均拒。
4. **F5**：签名前再取最终头并复检"0..30 块 + 头龄 ≤5 s + nonce/余额未漂移"，不合即拒；构造前检通过、签前漂移的反例。
5. **F3**：native_ledger_rebuild.py 字节未改；仍存在 SENDER_GLOBAL_CAP=48 / 0.5 s 间隔（:13-15,57,77,184）只记录不判失败。
6. **F4**：READONLY-SMOKE-T036.template.sh:6-7 与 UTC-REBUILD-READONLY-RPC-PLAN-R4.json 不再写 46 cap/500ms。
7. 逐 hunk 分类 early_smoke.py / native_wei.py 相对修前版本的 diff：收紧 / 中性 / **放宽**。任何未授权放宽（尤其资金帽、nonce/proof、头龄、STOP、锁）= 阻断。
8. 跑作者套件 + 第一轮 21 条反例 + 你新增反例，贴命令、exit code、stdout/stderr SHA。

## 禁止
不删除任何文件（无 rm/unlink/rmtree）；不改 CAND 原目录（只读，复制到 OUT 再跑）；除 127.0.0.1 桩外 0 网络；不读 ~/.secrets 或任何真实 key；0 签名上链；不使用任何共享临时路径文件，只用下面唯一 OUT。

## 交付
OUT="/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t045-review2-sonnet-20261015T190153Z"（自建，唯一）。review.json：verdict ACCEPT|REJECT、findings[{id,severity,file,line,evidence,cmd,exit}]、sha_check、cli_runs[argv,exit,stdout_sha]；REPORT-CN.md（中文，首段一句话结论）。
