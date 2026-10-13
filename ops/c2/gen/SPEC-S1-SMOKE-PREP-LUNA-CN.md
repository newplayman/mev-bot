unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 c2-gen 的三级 codex gpt-6-luna high，仅负责 S1-SMOKE-PREP。二级已独立验收 P7-v5：commit 2f95849a，S1 106/S0 100，30/30 静态市场闸。一级本 tmux 会话最新原话：“派 codex luna high 在新机暂存目录演练到签名前最后一道闸（直验生产钱包/nonce/配置/余额），出授权原文草稿 → 报一级”。这仅授权暂存与只读预飞，不授权签名、广播、部署到生产或实盘放行。
先读本工作树 ops/t2/c112/SPEC-S1-SMOKE-PREP_CN.md（任务细节）、ops/c2/PROTOCOL_C2_CN.md 末节、tools/base_liq/sender/sender.py / prelaunch_check.py / 相关测试、原授权草稿。不要通读仓库，不派下级。
所有本地工作在本独立工作树，不能改 ART 共享工作树或其他线文件。所有原始日志、临时数据、缓存放 DATA（下文），TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp，PYTHONDONTWRITEBYTECODE=1。
实现原 SPEC 的任务 A + B，并遵守这些补充边界：
1. 仅在测试中 mock 签名/广播，任何真实私钥内容禁止读取；止于签名前模式不得触达签名函数，也不能因 Sender 初始化而先读取 key。私钥只可 stat 存在性/权限，不打印路径以外的内容。不得启动常驻 sender/影子，不改变 RH_LIVE_ARMED，不移除任何 LIVE_STOP，不改生产配置或生产开关。
2. 新机唯一允许 ubuntu@18.188.1.151（ssh -i ~/.ssh/aws-rh.pem，BatchMode/ConnectTimeout）；新建 ~/base/c112-s1-stage-2f95849a-<UTC>/ 暂存目录，可复制候选代码、依赖、测试与只读演练输入。严禁写 ~/base/c112-s1/ 与 ~/base/c112/repo/，严禁动 PID 438283/908277/2133741；绝不连接节点 18.191.158.48 或 ~/rh，不碰 LAN/路由/节点服务。
3. 生产配置 ~/base/c112-s1/config.json 只读；不整份打印或复制秘密。只打印经允许的地址、数值、SHA、开关/路径和交易字段。RPC 只用免费 publicnode/mainnet.base.org，合计 <=50 requests，<=1 rps，逐请求计数（包括重试与 prelaunch）；预算用完即真实 BLOCKED，不换 IP、不用 key2、不用付费 API。不得请求 eth_sendRawTransaction/eth_sendTransaction/签名 RPC。不要输出带 token 的端点。
4. 首先审计 prelaunch 与 sender 所有文件/开关/ledger 写入点，确保 stop-before-sign 的输出只写暂存 work_dir，生产 ledger 只读；日 gas/止损历史须直接核生产账本，缺证据=UNKNOWN/FAIL，不能伪造空账本全 PASS。不加载 key 内容，不能调用生产签名服务。
5. 目标健康真实仓位来自已批 30 市场；同一固定区块 eth_call，要求精确 revert 0xddeb79ba。健康状态、chainid=8453、codehash、owner、pending/latest nonce、资金、开关、审批状态逐项 PASS/FAIL。不得通过修改生产配置/假余额/假 nonce/删开关绕过 FAIL。若 LIVE=false 或 LIVE_STOP 存在，明确区分只读预飞与正式发送闸，真实 BLOCKED，不把 NOT_ARMED 标成正式路径 PASS。验收目标是尽可能完整的签名前闸门证据，不要求为满足目标造假。
6. 单轮 <=3、tip=0.001 gwei、maxFee<=0.05 gwei、gasLimit=200000、单笔<=0.03USD、累计<=0.10USD，费用要包含 Base L1 data fee。fee 不能按 UNKNOWN=0。收据并无 revert selector 原生字段：说明将来如何用可靠 pinned replay/trace 校验，不凭空从 receipt 取 selector。当前任务绝无真实收据/真实发送。
7. 不 git commit（二级提交），交付完整 git diff --binary 到 DATA/change.patch、git status、changed-files 与 blob manifest。候选 staged 文件 hash 必须与独立 worktree 文件一致；明确标注“候选 blob，二级提交前不是 ART 发布版”，二级合入后按同一 manifest 重钉发布 SHA，不声称未发生的 ART 部署。
8. 在工作树写 ops/t2/c112/REPORT-S1-SMOKE-PREP.md <=40行，复制至 DATA；附命令日志路径、测试尾行、暂存文件 blob SHA、生产 nonce/余额/codehash/ETHUSD/区块/请求计数、每道闸结果与退出码。另在 DATA 写 S1-SMOKE-USER-AUTH-DRAFT.md（仅草稿、一级未审、不得执行），钉全部 sender 依赖 blob/配置 SHA、动态 nonce 与实测费用、停止条件；有 FAIL/UNKNOWN 必须放在首段，不能给出可以直接开批的完整授权原文。未知值不写0。
9. 全量 unittest（原106+新增mock），S0 pytest忽略 research/test_g4_s0_recall.py 与 test_g5_s1_viability.py，pytest -p no:cacheprovider；测试临时文件只在外置临时根。不删除任何已有文件/目录；禁 rm、git reset、force push、他人分支。不要安装大依赖到Mac主盘；Mac单进程<300MB，重计算不做。工具运行在前台；不得创建后台轮询/守护。
10. 从执行开始最多90分钟；遇阻先把其余独立步骤完成。最终报告首行[DONE]或[BLOCKED]，明确哪些实际核实、哪些未核实。必要时发 t2-notify，消息不得泄露密钥。仅代码+只读暂存，绝不签名广播。

独立 worktree: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s1-smoke-prep-luna-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-prep-luna-20261013
生产注册表基线快照: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json
