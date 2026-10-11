# G024BA 真实 fixture 离线核验

仅读取冻结的 G024AU/G024AV 两张索引及 provenance 指向的 body、ledger；最多 400 个输入/派生文件、150 对、3 个最终 fixture。
每个 tx/receipt 验证原 body SHA、ledger SHA、JSON pointer 深等；request id 由 ledger response SHA/path 绑定，request intent 仍为 UNKNOWN。
Transfer topic 在运行时用 Ethereum Keccak 计算，并与 M 常量比对；M 只调用既有 `cycle_closure.analyze`。
独立账逐 Transfer 日志按每个 actor/token 整数统计 gross in/out、delta 和原 logIndex，并逐项核对 M actor gross ledger。
正例要求 M `observed_token_cycle=true`、至少两个 Swap、同一 actor/token 有正 gross in/out 和正 delta、其他 token 在 dust 内。
失败与 singleSwap 反例取自 AV 原件；失败 gas fee 保持 native 计量，不与 token 流抵消。
输出最多三个原件绑定 fixture；不复制原始 body 文件。缺 trace、internal/native path、fee valuation 或 FX 时 full economic closure 为 UNKNOWN。
无实际正例时记录 `NOT_FOUND` 和 `NOT_TESTED`，不构造合成正例。

运行：`python3 tools/onchain_research/gen_g024ba_real_fixture.py`
测试：`python3 -m unittest tests/test_gen_g024ba_real_fixture.py -v`
结果目录：外置盘 `gen/g024ba/out`，含候选、独立 actor 账、coverage、输入输出 SHA manifest 和 pytest stdout。

父第二最终部分接受：7tests/37inputSHA/3数据产物复跑一致/17原件绑定/父36actor-token整数复算；3failed与2singleSwap已测。真实正例NOT_FOUND，M真实闭合fixture仍NOT_TESTED。仅固定17pairs范围已核实，泛化400file读取前门控未核实；父小修namespace chain读取，不导入子ops或WT产物。
