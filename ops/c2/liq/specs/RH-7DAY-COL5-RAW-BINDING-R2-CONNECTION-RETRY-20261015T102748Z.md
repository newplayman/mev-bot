unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。

RH-7DAY-COL5-RAW-BINDING-QUALITY-R2 唯一质量R2，R1已high，本单仍high。只修7day原生第五列适配，不是第三泛审，不做24h A/B重算(10:03用户已取消本线同题)、快线容量、慢速stateOverride、长采或真钱码。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-col5-binding-r2-retry-20261015T102748Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-col5-binding-r2-retry-20261015T102748Z/evidence-20261015T102748Z
ROOT_REPO=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
SOURCE_R1=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-native-col5-20261015T100931Z/evidence-20261015T100931Z
INTAKE=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t156-col5-intake-20261015T102313Z
root核6SHA/原16mock0/禁删0，但真实原counter.py及stdout证明：f*64/e*64任意hash无需对应raw就VERIFIED+req_resp_bound/source_index_matched=true；tx.value256/trace根0仍native_complete=true/入出0；CALL子value缺失填0也true。本单先复制到OUT新pkg，不改R1，18min前台、前5min实体代码；0RPC/SSH/联网，项目socket拦截。
必须修1 ProvenanceVerifier不能只校hash格式或给bool常量：source-index文件需由root给已核SHA，逐项真实请求/响应文件存在且重新流式哈希匹配，id/method/params/txhash/chain4663/blockN+hash+receipt(txhash,index)绑定。trace真实debug_traceTransaction必须request.params[0]=event.tx；response内常无txhash，靠真实request/response-ID/index绑定，不臆造trace.blockNumber。receipt必须同tx/block/hash；header若需要可引用已取body+index，不伪造。root预审source-index missing/unknown/tampered⇒UNKNOWN/AMOUNTS_WITHHELD，不能随便接受caller给64hex、自己算dictSHA就叫根认可。req_resp_bound/source_index_matched由实际匹配结果计算，不能写死True。禁相信输入verified/accept布尔或旧toy literal。
只能在一个明确TEST_ONLY上下文测试synthetic包，不允许删掉event.test_only就变真准入；生产路径外部source-index真raw证据缺一必须WITHHELD。index格式与实际已取Top20/一级Sonnet缓存的最小映射runbook给root，勿现场新RPC。
必须修2 trace原生完整性：root和tx两方value已知必须数值相等，from/to一致，任一矛盾UNKNOWN；若tx.value已知而root缺value需明确用哪个源且不能静默略掉顶层转移；若只有绑定真实trace.root.value已知可计一次，txvalue缺失要显式source，不假0。CALL/CREATE/CREATE2/SELFDESTRUCT未知/非法/负值/布尔value⇒UNKNOWN；不可把缺失等于0，除非有该tracer明确已审语义证据(本单没证据则UNKNOWN)。STATICCALL不搬币/DELEGATECALL/CALLCODE本身不搬余额，但子CALL仍按真实账户方向算；回滚祖先子树无效、receipt.status=0整笔价值变动无效仅gas，不能把失败交易支付/利润算真。未知calltype/破calls/缺fromto不能宣完整。
保留WETH Deposit/Withdrawal防双计逻辑(合并ETH/WETH纯转换净0)、真实UserOperation识别；对所有相关ERC20/WETH日志结构解析失败显式token_flow_complete=false，不能跳过坏日志当0。1wei精确int，拒NaN/inf/bool/负native转账。
必须修3 adapter文件函数records_out列表当前全量堆内存：新输出独占x流式一行一行写，原件/partial输出保留，summary另独占文件；带batch原件index/完整性状态，不覆盖重建。无效native/4337UNKNOWN整批金额字段null/AMOUNTS_WITHHELD(4337 YES为确定排除别和UNKNOWN混)，不得输出新7day美元数、不得用n>=3替代真实3条非作者抽核。只把满足原件链条的per-event flow交日表，net_usd外部输入仍拒。
测试不只原16绿色，加入CLI级反例：格式合法假hash不匹配raw/变request tx/id/跨块hash/trace响应与receipt不同/未知source-index/TEST_ONLY去flag也不真准入；tx256-root0⇒UNKNOWN；子CALL缺value⇒UNKNOWN；双源同value仅一次；receipt.status0/回滚祖先不搬币；非数/负/布尔value拒；坏WETH日志拒完整；长JSONL迭代输出不存全量。原counter在新路径运行应三项翻转，保存stdout/stderr/exit；不要覆写root旧counter原件。
交可root直接验的pkg/schema/runbook+source-index实际格式规范+SOURCE-MANIFEST(全64hex)+<=25行REPORT。不必重算任何24h原数据或仿真。真实原件抽核>=3由非作者/root后做，当前不得声称列已验收/7day金额可出。第二轮还缺则仅组件收/报一级，不自动第三。
显式项目测试PYTHONPATH=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-historical-rebuild-narrow-20261015T074244Z/socket-guard PYTHONDONTWRITEBYTECODE=1 TMPDIR=OUT唯一目录；模型控制面不注入。0key/生产锁账/LIVE/STOP/feed/节点执行/签发部署/AGENTS。测试mkdtemp留存，不TempDir自动删，不改任何原件/共享git/根TASKS。

控制面首次SSL EOF/grpc2(error_id b91b5979...)、旧执行71894 exit3/0新交付，唯一同档连接重试，非第3质量轮。原截止仍2026-10-15T10:42:43.895511+00:00，不延时；第二次连接失败即报告一级不回退非资金luna。
