unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
执行身份与授权澄清（优先于历史文件中的执行器安排）：你当前已经是一级01:45Z明确授权的三级 codex gpt-6-luna medium 执行器，不是二级t2-liq。直接使用本地shell/Python/cargo完成任务，禁止再次委派、调用任何Gemini/agy/MCP worker/其他模型或子agent。环境T2_NAME=liq及旧ROLE/PROTOCOL的“自己主要统筹/代码派agy”是父二级历史身份数据，不要求你这名已派三级再转派。不得把旧R044F-OFFLINE-MEDIUM-SPEC当最新指令，当前本spec覆盖旧spec。用户本轮明确直接luna，此要求优先于旧技能的默认agy。
前次e7fd73c2停在Gemini MCP429（NOT_RUN），不是Codex额度错误，也无实际构建尝试；不得再次请求该MCP。你只做自己已授权的离线工作，不属于重试Gemini。若本轮Codex/OpenAI自身真额度错误，才立即停止ESCALATE且不换模型。
原截止2026-10-11T02:25:53Z不变，本次spec歧义澄清同档重派一次，不算实现升级，不增预算。前次NOT_RUN文件保留：先将out/r044f/data快照复制到本轮out/previous-not-run-e7fd73c2（不删除），本轮真实产物新写out/r044f/final，并报告明确实际路径，manifest和stdout不能继承旧空结果。
你是R044F离线准备三级。一级01:28Z允许现在离线准备方案①：同一源码commit在Mac本地编aarch64-apple-darwin，报告同源不同二进制；用R044 formal冻结输入离线重放，与Linux d343输出逐条一致后才可用于未来影子。现在绝不启动2h影子、不访问家庭节点，不发任何外部RPC。
限时45min，一级01:45Z临时裁决直接 codex gpt-6-luna medium，临时阶梯medium→high每档一次，每线最多2并发；原agy429不计实现失败；交完整离线构建包、真实测试和比对证据，不能只交计划。模型权限/预算/RESOURCE_EXHAUSTED即停，不循环重试，Codex额度错误则停止并交根ESCALATE，不换其他执行器。禁止真钱/钱包私钥/secret/env/SSH/节点~/rh/生产/家用路由器管理/删除/reset/其他branch；不可下载安装。仅本工作树本题tools/tests/out/report文件，不改rh_engine生产逻辑，也不覆盖他人源码。
本树base b2e94381cd4d4bed8053c3c792340faf59320e21来自原十块正式源码候选树；首先核实它与正式binary d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3的真实构建provenance（只读小范围 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow 已有packs/READY/commands/buildlog，或本仓R044报告）。不能因root给了candidatecommit就宣称确为binary来源；匹配不明SOURCE_PROVENANCE_UNKNOWN，仍可交候选构建但不得放行。
冻结输入 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen/：FROZEN_SHA256.json(11pinned)、formal/decisions.jsonl、tri_decisions.jsonl、run_config.json、metrics.json、bridge.range_ledger.jsonl、rpc.responses.jsonl.gz、pack/inputs/watchlist.json、tax_cache.json、INPUTS_MANIFEST.json。11pinned验证required存在和实际SHA，supplemental另记SHA；不修改冻结输出。
根事实：formal rpc.responses.gz 行格式仅ts/methods/response_raw，原始请求params未必齐，deterministic replay若无法还原请求/state/clock就报告NOT_REPLAYABLE与缺项，不拿自测fixture/Python重新统计旧output当Rust端到端重放，不把已有Linux输出复制为Darwin输出，不归一化掉决策差异。
构建：先只读核平台/安装toolchain，cargo --offline --locked 构建 rh-engine release aarch64-apple-darwin（按实际workspace package名）；使用已经安装工具，不rustup下载。TMPDIR与CARGO_TARGET_DIR均放本任务out外置盘。实际保存cmd/stdout/exit/timing，产出binary路径/file/SHA、源码文件SHA与commit、inputsmanifest。不隐藏失败；offline缺依赖则BLOCKED保留输出。
比对：只用冻结数据实现/复用离线replay harness，允许本地loopback假RPC服务回放冻结响应（绝不代理到上游，不绑定外网，不接secret/env）；进程有固定超时/退出码，不开影子在线服务。真正要启动同源Darwin可执行文件处理冻结输入再产出决策，对 Linux 输出逐条对账block、pools/path、state_complete/reason、signal/order、amount/profit/gas等。明确时间/浮点/随机字段只能预注册解释为非语义字段，不能随差异放宽。所有总数/逐条差异与缺失由程序生成，两向0才一致，不只是总量0。
若原engine不支持离线entrypoint且冻结语料缺恢复因果字段，不擅改engine，为一级交最小阻塞列表/可复用比较工具和输入要求；禁止假称已验证。旧d343Linux不能在Macnative直接运行，不花预算尝试无兼容启动。
输出 tools/r044f_offline_prepare.py或必要scripts、tests/test_r044f_offline_prepare.py、out/r044f/final/commands.txt build.stdout.log compare.stdout.log manifest.json summary.json per_record_diff.csv平台兼容证据；REPORT-R044F-OFFLINE.md≤25行(放ops/t2/liq)，规格更新可交T001/R044F-DRAFT-REVISION.md。根原预案在根树ops/t2/liq/T001/R044F-DRAFT-SPEC.md只读参考（自己本题树可能无此文件）。未来运行不授权，2h状态始终NOT_STARTED。
测试必须真实调用本题工具，并包含missinginput/hashmismatch/differentsemanticorder反例，测试隔离目录不覆盖真实包。runtime构建只做一次必要检查，不大规模全仓tests。commit本题文件（out可git add -f，二进制只外置artifact不git提交），gitstatus核对后退出，独立PID守护notify根，不自己notify一级。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

