[DONE] P1/P2离线门修复交付；C3及真钱运行仍NOT_READY
快照：2026-10-09 10:10Z；worktree wt-liq-l1-c3 / branch liq/l1-c3；HEAD 85d1b9cdf05cb556ce98736642b966602e2429ca，clean；仅本线改动，未改父/其他分支。
父review基线：a30666e970af2fe38bb7ae85a1d30f748271f9b7；本修复commit `85d1b9c Bind operator gates to external approvals and finality`。
新增commit文件SHA256：operator.py `edfbe71e8a03396b0bb859d9d8ee5b1e814ffcce4ae50b2c0dae96984dd57e27`；operator_rpc.py `6ecd59c4d36b3b178c29856a211fe5d6b8d82d0e81f219833174f0d76443f104`；operator_plan.py `84ed529ffb2866826ab7339a9c5598feb7b94d71c24949c9064b0b5df11a445b`。
定向验证：`python3 -m py_compile ...`成功；`pytest -q tests/test_liq_wsnet_operator.py tests/test_liq_wsnet_operator_rpc.py tests/test_liq_wsnet_cashflow.py tests/test_liq_wsnet_plan.py` → 32 passed。
pytest原始stdout：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-c3-operator-fix-20261009-1010-tests.stdout` SHA256 `cdfc2145a6b9450efd4d3516a3873630465069fdd4758df6f655c64b12e6cdac`。
P1：`operator.py:154-339,342-348,545-707`授权默认false；JSON声明本身不授权。runtime须另传manifest外trusted Level1 record path+SHA和精确确认短语`AUTHORIZE_LIQ_WSNET_LIVE_SEND`；外部record绑定规范化manifest SHA、approval_ref、C1/C2证据hash；每次派发重验manifest/record/证据文件hash，篡改即撤权。
信任边界：不加PKI；trusted record SHA必须由用户/一级运行入口从受控配置独立提供且不从审批JSON读取。普通库调用者仍可显式传入参数，当前无真钱CLI提示/受控入口，故绝非完整放行。
P2回执：`operator.py:84-105,611-707,708+`读取receipt后，以`eth_getBlockByNumber`核blockHash，取链头确认数并二次核同一canonical hash；深度不足、reorg、RPC异常均UNKNOWN，不写terminal RECEIPT、保持event/executor锁、绝不自动重发；recover同规则。
P2池来源：`operator_rpc.py:208-307`要求runtime外部pin的pool SHA与原始measurement evidence SHA、独立expected chain 4663/provider集合；证据内容必须覆盖各endpoint provider/chain/method/rate，配置能力不能只靠JSON自报。实际共享rh pool尚未提供/验真，本轮无真实provider验证。
R004 429：`operator_rpc.py:73-145,343-438`按endpoint将连续429指数退避写入共享文件状态，成功才清零；READ可轮换到其他已核endpoint，send绝不切endpoint/重试，保持UNKNOWN处理。
R004 Alchemy <10%维持观测目标而非默认硬拒；只有RH支持与measurement受信pin才启用，计数/超目标可持久复核；可由reviewed config显式开启breaker。BlockRazor继续disabled。
25秒预签：`operator.py:108-132,545-707`只接受距due约25000ms（review tolerance）且只读clock-offset reader在review上限内；dispatch不用调用方伪造now，重新读取STOP/clock。源头feed、chrony reader集成与完整服务CLI仍缺。
零发送计划CLI：`operator_plan.py:13+`只输出时间窗口计划，恒`broadcast=false/network_access=false/live_readiness=NOT_READY`，不读approval/key、不连RPC、不启动operator。命令草稿：`python3 -m bot.liq_wsnet.operator_plan --target-time-ns "${TARGET_TIME_NS}" --clock-offset-ms "${MEASURED_CLOCK_OFFSET_MS}" --max-clock-offset-ms "${REVIEWED_MAX_CLOCK_OFFSET_MS}"`。
本机实跑dryplan exit 0，输出`WAIT_UNTIL_PRESIGN_WINDOW`、`broadcast=false`、`network_access=false`、`operator_started=false`、`live_readiness=NOT_READY`；原始stdout `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-c3-operator-fix-20261009-1010-dryplan.stdout` SHA256 `d9c3ad2fc25bce92b1d513d6cf3924e9c235d6f3832424210325633e5805bbc6`。
`cli.py:280-285`旧`--real`拒绝不变；`safety.py:168-170`旧广播入口恒拒。官方JSON-RPC adapter仅代码路径，尚无可信pool/用户runtime入口；BlockRazor RH endpoint/method/auth/header/token/5RPS仍未知，不宣称双路线C3完成。
本轮fake/local-only：公网RPC=0、SSH=0、真实密钥读取=0、签名/广播=0；所有PASS输入均为pytest临时合成fixture，未生成生产审批/pool。
真钱/用户部署/充值仍需真实C1/C2、可信Level1/pool、25s时钟/调度接线、BlockRazor一级裁决及父独立资金路径high review；本交付不构成放行。
