禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
【待一级派发草稿，不是已启动任务】用户执行器阶梯v3：同任务agy2两次不达标、codex gpt-6-luna xhigh两次仍未完成，现仅一级可派第三档sonnet-5.5 high。任务为T234 gen/非签名S0实现，明确不签发/读key/连feed/运行生产。请一级以第三档执行器接续本包；二级没有自起第三次codex或改派其他model。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。


冻结commit=830e736875d2f542984b7b8a8e633dc86b8dcd98，自有detached WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-scheme-a-t235-x5y55bqu，实际clean；snapshot/manifest=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t250-tier3-escalation-_3e3vfw0/ROOT-ACCEPTANCE.json和source/。建议一级以该commit新建独立WT(外置盘wt-*路径)实现，避免改主共享分支。root已核8present保护SHA+1基线缺失项一致，40固定小测/0failerrskipdeny/driver原版未改，源码AST/禁删0；不以40小测当闭环成功。
本任务仅同7业务路径(见approved SCHEME-A-SCOPE-T234-CN.md)：ops/c2/gen/scheme_a_t234/gen_c112_base_shadow.py；research/scheme_a_registry.py、scheme_a_candidates.py、scheme_a_head_source.py、s0_candidate_loop.py、position_pricer_b.py、schema_validation.py。测试5: test_scheme_a_registry/candidates/head_source.py、两个既有test_s0_candidate_loop/test_position_pricer_b里的SchemeALiveContextTests。4冻结模块、pa整数算术、sender/fresh_gate/s0_continuous/s0_shadow_sign、生产启动器不得改。source/与protected/均只供审阅，禁止将“快照可写”理解为扩大白名单。
**先看精确残余**：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t250-tier3-escalation-_3e3vfw0/LUNA2-REPORT.md、LUNA2-RESULT.json、LUNA2-INTERFACES.md。作者没有造假完工：真正的raw parser已能读完整原始格式fixture；gen联合logs有严格Oracle trigger输出；receipt公开API restart/物理80/81边界及canonicalJSON reader有局部证据，可保留；主要缺口依然明确。
1 production raw replay coverage/snapshot/events/IRM整数完整解析尚缺，schema只认synthetic coverage；真实RAW_LOCAL完整输入不能产scheme_a_v1。不要把缺真实vault原证当代码无需实现raw replay路径理由：缺数据应UNKNOWN，但同一真实解析器可用明确synthetic raw bytes做正链。raw manifest元数据只能自述的源码身份/epoch边界不能夸为已认证。
2 Gen emits scheme_a_trigger_v1 UNKNOWN，未组完整candidate；S0入口不调用replay_and_filter_candidates(根AST/作者均核)，不存在gen原始证据→registry/全重放→carrier→S0真实pb quote的正链。核心门槛n=0，须实现实际入口并用只mock末网络传输的完整fixture证明，不能只import/helper/mock collect+quote。B/H/S/C/N不混，H=B/B+1，原采集时间/3-6-30/身份/STOP/未知拒全保。
3 head constructor/poll注入已写但没CLI/已许可localfanout适配；旧enable默认off保研究行为，真实新模式须有明确可注入head消费/fallback接口，不能始终disabled还称接好。只本地fixture/现有已许可输入；绝不新连官方feed/WS/偷publicfallback。
4 receipt adapter不能处理自己journal外的旧store pending；完整cursor异步推进/普通事件0/paused0/并发/重启trace尚缺。保留已物理边界reserve+锁，不回退caller++1，不改冻结模块接口；必要的适配局限如确需范围变更报一级，不私迁移原pending。不取整块receipts。
5 canonical JSON原地更新+审计journal已恢复供旧路径读取的局部证据，外部controller瞬间partial读的fail-closed行为未实核。必须兼容外部既有cursor/HB/gate读者，不能把运行事实换成只有gen认识的journal；原格式/源时间不改。S0 live4/batch与2/quote含物理重试、历史120不变须完整trace，不以cap常量代替实际可报价。
**精确原件路径（已全部exists+SHA核，不使用T233简称目录）**：
- /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-t233-root-bounded-gcdj6248/SAMPLES.json
- /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-t233-root-bounded-gcdj6248/api_2.raw.json
- /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t241-root-audit-e27gqpar/THREE-RAW-RECHECK.json
完整原call路径在上述JSON内部。3真实市场/12feed解码已核，缺vault/scale/部分epoch事实继续UNKNOWN；不补RPC、不伪造为无vault。上轮T233/SAMPLES路径简称是文案问题，此处已纠正，不将文案问题计模型失败；升级依据是本来就明确的未实现核心调用链。
**验证/交付**：只运行本包FIXED-TEST-DRIVER.py精确3模块+2测试类，不整仓discovery/Anvil；新OUT/test-run-01等不覆盖原证，网络/进程deny计数必须0。正例用明确synthetic raw bytes通过production parser/实际gen和S0入口；负例缺覆盖(非空无关日志也拒)、未知raw/假元数据、future/age、foreignfeed/错borrower/topic/removed、B已清算/IRM错误、H/B0/cache、receipt物理80/81跨重启/异步cursor/paused/ordinary，raw不足UNKNOWN。最终REPORT逐项已实现/NOT_IMPLEMENTED、RESULT动态指标/完整trace数、INTERFACES真实消费者、SHA与diff/actualstdout/exit；只commit白名单英文。
0实际RPC/HTTP(含免费paid)/SSH/新feed/WS/localhost/key/生产服务；免费200+2窗口仍待代码就绪一级放行；午夜旧continuous不恢复，晨间部署仍本人原文，T249失联诊断缺4xx/CF免责不自动放行旧端点。时限/资源由一级派发时具体设置，不把本草稿当隐式运行授权。完成后先非作者审与获批只读预飞，未过不LIVE。
