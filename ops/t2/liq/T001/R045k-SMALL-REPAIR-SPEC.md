unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你已是三级luna medium，自己直接做离线小返修，禁止MCP/agy/模型/子agent再委派。R045k原预算截止2026-10-11T02:44:42Z不变，只一次小返修，不升级不加预算。保持原spec所有安全硬线：0RPC/网络/SSH/钱包/secret/env/真钱/节点/生产/删除/reset/他人branch；仅本worktree本题files、外置tmp。
根首验：原2tests仅selector，主流程缺必需反例；完整tx4与success24746是不同scope，当前for receipt开头if h not strict_join:continue把无calldata的poolTransfer扫描也砍到4笔。因此report0poolTransfer只4tx子集，不能代表receipt全集。本轮新输出，旧data快照复制保留不删，未gitcommit也是缺交付。
必修最小范围：
1 全部无冲突成功receipt扫描UNCLASSIFIED_POOL_TRANSFER，不要求fulltx/calldata；独立身份/strictTransfer ABI/removed/malformed过滤。receipt from/to用于观测，缺字段保持UNKNOWN，不推sync/skim/余额实收。callshape循环仍只strictjoin的fulltx，sourcecoverage把fulltx/rawreceipt/pooltx三个scope分开。
2 同tx Swap/Mint/Burn条件正确计算归属；其他V3 topic也应隔离相关歧义，未证primaryV2即不VERIFIED。跨sourcefulltx内容冲突不得lastwrite覆盖，缺input与from/to/value/bn/index等统计KNOWN与UNKNOWN。runtimeselectors不变。
3 针对run生产函数真实fixture测试：无calldata却有pool→receiverTransfer必须产生UNCLASSIFIED不是SKIM；failed/conflictingreceipt排除；unknownpool/malformedpadding不能VERIFIED；receiver不符与缺Transfer不能闭环；sync不能profit；缺prestate/gasvaluation保持UNKNOWN。测试仅调用decode/常量不算pipeline反例，至少真实run处理合成缓存并检查artifact/summaries。fakeOUT与report隔离，不能覆盖真包。
4 zero denom DEGENERATE，old poolTransfer0撤回并真实重跑。给3个实际case（候选不足则明确normal/fulltx负例，4现存fulltx全列也可以），真实完整hash/block/log索引/raw字段/来源行SHA，不能用fake例代raw抽查。
5 写tools/tests/REPORT-R045k.md≤30，真实source/outputsSHA/coverage/gaps/commandsstdout，actualtests结果。git add仅本题明确file后commit，status检查。不要读全summary给模型导致巨量输出，字段摘读即可。根要求的真实研究不能只读四笔就“完成”；如果无证据则部分UNKNOWN可交，不外推机会结论。
保持本题skim-call-vs-unknownTransfer身份逻辑，别新研究收费/Swap套利或发补采；原稿已观察fulltx4/24746覆盖0.016164%，新报告用实际重算并记录scope。经济n0为UNKNOWN/待命，不推进/放弃。完成后提交SHA退出、PID守护通知根，不自己notify一级。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

