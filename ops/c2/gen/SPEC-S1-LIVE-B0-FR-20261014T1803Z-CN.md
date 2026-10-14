禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录仅tempfile.mkdtemp或Rust.keep/into_path只建不删。禁止reset --hard/force-push/他人分支/SSH/真实RPC/API/key/钱包/真实签名广播/LIVE/生产启停/~/rh/key2。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负可接受、不要粉饰。
2. **禁止用形容词替代计算。** 一致/优于/充裕等紧跟数值与差值；无法折算说明原因。
3. **判据退化要自己发现并报告。** 分母或样本退化标DEGENERATE并排除总判。

ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
WT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/wt-s1-live-b0-fr-ehic010o
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-live-b0-fr-code-ehic010o
BRANCH=codex/s1-live-b0-fr-ehic010o

S1常设LIVE前置同批钱码，codex gpt-6-luna high（发送/签名前闸钱码例外），本线同时1执行器、RH优先。独立WT基准9ed4bc2c（完整R10候选sender SHA062e8adf2087d521c942f1bf29fe9cf264b2ca9dfee510748b66a070d1c04d06）；不是root旧7db fullsender，也不是K1 probe。只在新WT改tools/base_liq/sender/必要money模块、tools/base_liq/research/opportunity_generator.py及注册表监控选择必要模块/离线测试；不改已部署合约code/生产配置、R5/K1 stage/账、observer或其他分支，不合R11冒烟harness修复。
先读ROOT下ops/c2/gen/SPEC-S1-POST-SMOKE-B0-FR-CN.md（其WAIT_SMOKE旧状态由本授权覆盖）、S1-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md、REPORT-T112；这些未在9ed则用ROOT绝对路径。K1真tx已收尾，nonce2，实费476219120079wei=$0.001157423002894，20倍=.023148460<.50；DATA/lite-k1-closeout-nr2295yf有原录制raw。禁止实际key/RPC。
必须实际实现与必要测试：
A B.0-2普通链上minProfit=max($0.50,20×实测失败成本)，当前floor.50，loan原子单位向上取整；不能symbolic1/只输出门槛不改实际unsigned calldata。坏成本来源/价格/单位/NaN/bool则0签发；以K1实际receipt/fee冻结测量源或已有ledger确定字段，不把L1预飞上界当实费。崩盘max(5gas,10)等更严格P7照旧，无崩盘repay名义cap。
B 总priority出价<=预计净利40%，取消1.50固定帽。G扣路由成本但未扣gas，C0基础gas+L1上界，B priority：B<=.4(G-C0-B)即<=2/7(G-C0)；不把G当净利。实际Sender准备/签前路径都过新fee/minprofit，保20/30/50日帽、40余额、既有净亏10和未决预留；UNKNOWN failclosed，旧10%/1.50分支不可绕。
C 监控241（全universe非原30），执行仍逐代币/已审registry/行情深度/policy，不把s1_eligible造true；未审/恶意/错误symbol/缺数据0签发，HF<1全量评估留账。线上registry不原位改；离线仿241/已批30fixture。
D F-R1 sender签前每hop独立pool身份：固定官方factory白名单与method/config钉manifest，从池token0/token1/fee或tickSpacing/stable独立得键，factory getPool/getPair或已证官方CREATE2==pool，核方向/拓扑。不能信producer/cache、假factory配置、未知initCodeHash或只比pool.factory。UniV3/Slipstream/Aero方法以本地官方source/fixture，缺官方地址原证只拒该type列gap，不编。实际mock sender入口测假pool/factory/零pool/键错/方向错/RPC失败，normal/crash均不可绕，sign/send0。
E F-R2每中间币只Base精确{USDC,WETH,EURC,cbBTC}∪已审collateral，规范地址不信symbol，未审/UNKNOWN/FoT/rebase/hooks拒，cbBTC/weETH只现行发行方代理豁免。签前与canonical15后逐资产核loan/collateral/所有middle及既有受保护集合，去重余额/delta/residual；未知非0，不自动兑换/提款/approval，未收尾不可下一笔。实际send/receipt mocks测partial残留/旧余额下降/middle留存/重复币/读取和持久化失败/预算不足，字段落ledger且被summary消费。
F 四验只读入口：复用同一真实LIVE准备逻辑，让root新机stage可调用不读key/不签发/不写gasintent、不要求live=true，不借smoke pinned健康旧harness豁免。可复用9ed只读准备器，只补LIVE窄域；列CLI/config例子和明确UNKNOWN拒点。禁止把K1/R5旧账搬入后清零。K1人工reconciliation保历史UNKNOWN，给出只读费用归并证据接口，不私修旧账。
边界：本轮核心B0+FR1/2；审计常设R2额外生命周期（P7自动/回滚10或UTC日回滚gas>1/UNKNOWN或成交亏一次停/168h+350/observer3-head6-HB30），能小而完整同批则实现测试，需大子系统准确列残余，不谎称全信封合规。只要资格未齐不可live。
前台测试不后台报成功；全sender/prelaunch/S0受影响回归stdout/exit，反例实际翻转；基线fail精确9ed复证。测试自动清理机械替换保留目录后跑，不改实质判据。0网络，有缺官方依据报root查；不跑代码在18.191节点。
交付commit/clean/source和diffSHA/REPORT/RESULT/真实mock覆盖边界/完整stdout/只读stage说明。只提交允许源码，不混root报告或别线。10min发一次中途状态继续，目标18:35Z；至少把完整核心做完，不以计划代交付。
