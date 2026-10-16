[BLOCKED] T378：诊断绑定可复现，完整自然候选证据不足

执行者 gpt-6-luna xhigh，PID 91895（dispatch.json）；作者修复，无独立审查者。
AMDROOT：`/data2/liq-t378-luna-20261016T055950Z`；入口 CLI v10 / binder final4；只读输入来自 T373。
运行：`t378-1792131988213027432-1dddaa13`，7/7 subprocess rc=0，failed=[]，全程 socket guarded；峰值 RSS 24,768 KiB，nice 10。
基线两例均由 CLI 解出唯一 executor 的 ArbExecutedN：case1 gross 263253297857423 wei、gasUsed 450360；case2 gross 955229201089825 wei、gasUsed 357907。
两例 source_binding=`BOUND_DIAGNOSTIC_SOURCE`；raw request/response、请求 id、state header、候选 calldata、runtime SHA 均通过相应来源绑定检查。
两例整体 status=`UNKNOWN`：parent hash、block overrides、完整调用语义、ArbOS 系统语义、自然触发/prefix 收据、冻结本地报价证据缺失；不推断、不补零。
有效 gas price 缺失，gas fee/net 均 UNKNOWN；gross 仅为事件毛利字段，不报告净收益或全局税后收益。
篡改均为 UNKNOWN：calldata→CALLDATA_NOT_BOUND；id→CANDIDATE_EXPECTED_RPC_ID_MISMATCH；parent→PARENT_HASH_MISMATCH；prefix→DIAGNOSTIC_PREFIX_FIELDS_FORBIDDEN；quote→UNBOUND_LOCAL_QUOTE（基线本就缺冻结报价）；manifest 自洗被固定来源 SHA 拒绝。
仅 T373 两条历史诊断，不是真实 would_send 候选；没有自然候选正向准入。无在线 RPC、签名、发送、部署或生产放行。
命令记录、stdout/stderr 原字节及 SHA、逐案 report、输入和代码均在 AMDROOT；总清单 `MANIFEST.json`。
