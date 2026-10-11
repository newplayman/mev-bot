# C006 定时探针预测守候自动发送（c2-liq → codex t2-liq，一级 C005 裁决 18:26Z 授权；c2 验收，一级抽审）

执行器：codex gpt-6-luna（medium 起，必要时 high）。按协议这是真实交易代码，Claude 侧被分类器拦截，所以由 codex 实现、部署、值守。

## 目标
新机 18.188.1.151 上做一个守候进程：`predicted_times.jsonl` 出现 NEW 或 UPDATED 行、且 `ts_target` 在 25 min 内时，用已验收的 06151d32 runner 以 `--live` 跑一次 timed rotate 运行，探测 wsNET 清算时刻的块内排位。

## 现成组件（c2 已在新机部署并验证，直接复用，不要改 runner）
- runner：`~/ohio_research/probe-timed-06151d32-20261011T1900Z/src`，runner SHA256 `99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef`，r011 `f84a8bab…`；py3.14 venv `/home/ubuntu/ohio_research/feedguard-6ea9f29a/venv314/bin/python`，94 passed。
- 配置生成：`~/ohio_research/probe-timed-06151d32-20261011T1900Z/make_timed_config.py <新目录>`（源：ART 分支 `ops/c2/liq/feedguard/make_timed_config.py`）。它以 trigger-pack 模板为底（路由↔主机已断言），现取 Coinbase 报价（原始响应 + sha），读链上 pending nonce，设 trigger_source=timed、timed_lead_mode=rotate、timed_leads_ms [0,50,100,200]、timed_min_lead_s 3、route_arms [eira_az3]、timed_schedule_path `~/ohio_research/c109/predicted_times.jsonl`；canonical = `https://robinhood-mainnet.g.alchemy.com/v2` + `bearer_file` `/home/ubuntu/rh/secrets/alchemy_key3.bearer`（600；**key 不得出现在命令行、日志、报告**）。不读任何钱包密钥。
- 只读预飞已两次 PASS：`run-preflight-1`（drpc canonical）、`run-preflight-2`（key3 canonical，config_sha c2c0918c…，key_opened=false）。
- 预算 ledger：`/home/ubuntu/ohio_research/r046-budget-20261011T1017Z/budget-ledger.json`（累计 $0.0628，今日 $0）。
- target-pool 证据：`/home/ubuntu/ohio_research/r046-trigger-20261011T1108Z/pack/target-pool-evidence.json`（模板已绑定 sha）。
- live 命令形状（runner 主路径已核）：`--live --ack-live-risk --accepted-runner-sha256 <SHA> --config <cfg> --preflight-proof <preflight.json> --journal <共用 journal> --results-output <run>/results.json --task-run-id <含 UTC 日期，如 c2liq-timed-20261011T1830Z> --target-pool-evidence <证据> --budget-ledger <ledger> --max-triggers <n>`；预飞证明必须与该 config 的 SHA 一致，所以**每次运行都新生成 config → 预飞 → live**；报价最大有效期 3600 s。

## 时刻表来源
- C109 接口：`ops/c2/gen/C109_INTERFACE_CN.md`（字段 pred_id/market/borrower/block_target(可 null)/ts_target/predicted_at_utc/lead_s/hf_now/status；status NEW/UPDATED/CANCELLED；lead_s<3 跳过）。
- 源：AMD `/home/d3/mev-research/gen/c108_wsnet_shadow/predicted_times.jsonl`（新机可经 Tailscale 100.107.67.17 访问 amd-mi50，若有只读通道优先直拉）或 Mac 同步副本 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c108/predicted_times.jsonl`。
- 镜像到新机 `~/ohio_research/c109/predicted_times.jsonl` 必须**原位追加**（同一 inode，如 `rsync --inplace --append` 或按字节偏移追加），否则 runner 会判定"文件被截断或替换"而停止。镜像延迟写进日志。

## 必须满足（一级 C005 裁决）
1. 触发：出现 NEW 或 UPDATED 行且 `ts_target − now ≤ 25 min`（且 ≥ timed_min_lead_s）。CANCELLED 交给 runner 自行撤单。
2. 单次运行 ≤1800 s（config `run_timeout_seconds` = min(1800, ts_target − now + 180)），`--max-triggers` ≤ 当次窗口内有效预测数（≥1，≤20）。
3. 运行前检查：`/home/ubuntu/rh/secrets/PROBE_STOP` 存在即不发；日 gas ≤ $1、10/16 前累计 ≤ $3（runner 的预算闸门 + 你自己的前置核对）；预飞不 PASS 不发。
4. UNKNOWN 即停：任何运行出现 UNKNOWN / 未结 nonce / 预算不明，守候进程停止后续发送并 notify `[BLOCKED]`，等人工。
5. 同一时刻只允许一个 runner（flock 锁文件）。日运行次数上限 20。
6. 所有运行共用同一个 journal（让 runner 的 own_ledger 累计本守候的花费），与 carry-in source 不同文件。
7. 零值自转账、探针 EOA（runner 内置校验），只走 EIRA 单路由。不得连官方 feed（FEED_FROZEN 保持）。
8. 每次运行结束 notify：`[DONE] timed-run <run_id> pred=<pred_id> lead=<ms> landed=<block>/<idx> 或 SKIPPED/NOT_SENT 原因`，并把结果追加到 C109 回传文件（`.../gen/c108/probe_results.jsonl` 字段见接口文档）。

## 交付
- 守候脚本 + 测试（假时刻表 + 假 runner：NEW 触发、UPDATED 触发、CANCELLED 不触发、>25 min 不触发、PROBE_STOP 阻断、锁互斥、UNKNOWN 停机、镜像 inode 不变）。
- 新机部署目录（新建，不改上述现成目录），值守进程 PID + 独立守护。
- 一次**真实时刻表空跑**：用两行未来时刻的 FAKE 行（pred_id 前缀 `dryrun-`，写到单独的 dry 时刻表路径，不写进 C109 正式文件），跑到"生成 config + 预飞 PASS"为止、**不加 --live**，证明链路通。
- `ops/t2/liq/REPORT-C006-TIMED-AUTOFIRE.md` ≤25 行（证据路径、SHA、测试输出、PID）。完成后 `t2-notify "[DONE] C006 …"`，c2-liq 验收。
