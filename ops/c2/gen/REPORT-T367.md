[DONE] T367 T364部分接受候选清单；真实费用工具拒收

UTC 2026-10-16T14:42:05.170452+00:00。88215实1202.197s截止/日志375B，交59真实候选清单与两Rust源/两bin，缺COMMANDS/READY/编译exit/运行原件。root重算首8跨档唯一集合59/manifest59，缺0/extra0，原清单接受。
拒工具实质原因：collector.rs :508–510真实分支仅打印READY、没有请求或处理候选；offline_replay.rs仅合成mint/init fixture，不执行59真实N输入；:330写死59结论。写模式std::fs::write等保全缺陷也须机械改成新文件，不能单凭bin存在报工具可用。
root未运行其默认账本模式或合成fixture；只读核真实累计账SHA32ddd6b6…/1433528/1849原样，与T365 INPUT-PROOF相同，无新增RPC。
原真实历史replay main.rs已实读，只提供两候选prefix quote/calldata，不是REVM气费回放。已定位正确冻结函数bin/g2_live_shadow.rs :663–697 simulate_candidate、:824–839费用公式，以及g2_live.rs LiveDb/ProbeDb。原式gasLimit×basefee与安全margin，不新造费率，不将未录L1机制自行填值。
T368同任务第二质量轮已实际派，仍0RPC，root过准入才可在剩566472逻辑读内按原授权真实补录；不能把初稿UNKNOWN当工具完成。
