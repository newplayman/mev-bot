# T047 有向代币环结构比较（二级更正）

实际数据源：T006e_primary/actual_spray_accounting.json 的146条strict现金路径；T025_run4_tri_decisions.jsonl 56354研究记录；feed/T002-capture/formal-inputs.jsonl 的3023池元数据及T031_focus_inputs/tri3_focus_watchlist.json 1080池配置，合并3413，重叠token字段冲突0。元数据是所提供快照，不认证历史连续性。

二级独立代码重建每条有序池路径，从cash cycle_token起，逐池token0/token1切换，检查首尾币一致。当前提供元数据下146条均能闭环；这只确认条件性结构，不证明历史区块实际ABI身份。37三腿：exact anchor+direction+poolsequence匹配9，rotationonly3，reverseonly2，poolset absent23；另外108双腿、1四腿为形状不对应。

9 exact路径原始现金USDG232844；rotationonly101816；reverseonly72587；absentpoolset USDG715145/WETH17932458677954。各币分别一次计数，不相加、不转美元。全部bucket raw守恒到USDG4014533/WETH116310412169117。

9/37=24.3243%是不同窗口的结构交集，不称捕获率、当前真实短板或错失75.68%收益。研究记录不含历史现金同块信号或可执行深度；qb+1存活、quote有效性及我方净EV均UNKNOWN。worker动态verdict中的正负/认证判词不采，事实以T047_primary_independent.json为准；原workerJSON命名primary不表示二级独立验证。

10tests实际复跑通过。未来新输入还需typed完整地址、冲突/metadata attest检验，当前工具不是历史身份认证器。未部署或RPC。
