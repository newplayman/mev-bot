unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。

CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-native-col5-20261015T100931Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-native-col5-20261015T100931Z/evidence-20261015T100931Z
ROOT_REPO=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
18min，前5min落实体，不后台/不自派/不commit。仅OUT新文件。项目Python显式PYTHONPATH=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-historical-rebuild-narrow-20261015T074244Z/socket-guard PYTHONDONTWRITEBYTECODE=1，模型控制面不注入。
新7day必备第5列工程，不是24h A/B重算。一级用户10:03明确取消本线A/B同题，归一级Sonnet；你绝不能做A/B普查、快线竞争资格、慢速130模拟、eth_call/stateOverride或新长采。只在OUT写7day纯离线native ETH净流+4337排除适配与schema/测试，0网络。原AB50091已因用户新令精确TERM，勿恢复其任务。
输入参考：ROOT_REPO/ops/c2/liq/INBOX.md末两节；当前7day daily R2=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-table-r2-20261015T094638Z/evidence-20261015T094638Z，原件只读。该R2已改缺flow/gasFX的net999反例，但ROOT_VERIFIED_PROOF_SHAS含非64hex的toy literal，绝不能作为生产证明，也不能一串hash就当真；缺实际原件/索引时全UNKNOWN/不出金额。新col5 wrapper不继承这个假准入。
ROOT真实源索引=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t154-corrected-census-inputs-20261015T095810Z/source-index.json，源05-netflow2.py是Sonnet150原件净流参考(不是通用正确性的证据)，metadata.stdout含150净流与final_rows。Top20真实receipt在/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-k2-top20-capture-20261015T085518Z/remote-capture；仅读最多5相关样例辅助接口，不重算24h。
交pkg/native_column5.py、native-evidence-schema.json、可接日表的adapter CLI、manifest、原测试stdout/exit+<=20行报告。第五列逐事件：native_in_wei/native_out_wei/tx_value_counted/trace_source_sha256/weth_wrap_adjust_wei/normalized_eth_weth_net_wei/userop4337_state(YES/NO/UNKNOWN)/evidence定位与native_complete。金额单位整数baseunit，地址大小写规范，保留每个参与者的收支不默认tx.to=profitaddr；ETH/WETH合并为同一经济币，其他币库存要单列，只有一币净正/其他全零才已证closedloop。
原生流：tx.value与trace根value重复只计一次且核根from/to/hash一致；成功内部CALL/CREATE/CREATE2/SELFDESTRUCT真实value各自入出，DELEGATECALL/CALLCODE不算余额搬动；任一祖先回滚则整子树无效；trace缺失与0不同，未知类型/破树UNKNOWN。WETH固定0x0bd7d308f8e1639fab988df18a8011f41eacad73的Deposit/Withdrawal识别mint/burn Transfer是否同时发出，不能双计；纯wrap/unwrap在ETH+WETH合并后净零，手续费另外由receipt算一次，不能把native流出换USDG当无本金利润。
4337用户操作按真实receipt/trace中EntryPoint/handleOps/UserOperationEvent证据识别(直接或内部)，不要仅用0x4337前缀去猜完整地址。可从Top20真实0x7b254cb6 receipt或源代码提完整来源，给known topics/selectors计算依据；明确智能钱包普通套利不能一概当4337。YES用户操作剔/独列；UNKNOWN不混主桶。
输入必须引用真实tx/receipt/trace原件+root认可index，严格req/respSHA、txhash、block/hash/调用method与params绑定；TEST_ONLY fixture永远不能转真实数据可用。adapter向daily-table传经核flow，不接受外部net_usd。userop/native_complete未齐整批金额字段null/AMOUNTS_WITHHELD，计数/coverage可出。正确口径未通过前不准输出7天金额，不能把旧金额重新标已校准。
至少反例：只有tx.value/内部value/根与tx重复/回滚父成功子/DELEGATECALL/value缺失/Deposit只有事件与同时mintTransfer两类/Withdrawal pureconversion/4337直接与嵌套/智能钱包普通tx/缺traceUNKNOWN/整数1wei/错SHA或跨块拒/TEST_ONLY禁真实准入。只复用小fixture，原件不删不覆盖，不编任何真实盈利结论。根后nonauthor high验>=3原件才可数字喂闸；本单只码+test，先交可接接口，无需重做日汇总引擎。
