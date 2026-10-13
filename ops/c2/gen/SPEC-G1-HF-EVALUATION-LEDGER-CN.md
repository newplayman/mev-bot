# G1④ S0全部HF<1评估记录（准备稿，WAIT_S0_FIX/WAIT_SLOT）

接在S0 watch worker恢复验收之后，另独立WT派agy默认medium；不是改sender/nonce/资金，不占R5冻结manifest，不因准备稿启动代码任务。总资格截止10/16。

目标：对每条实际进入observer→S0的HF<1记录，在dust/minProfit/白名单/route/费/预算过滤前有持久评估记录，含低于minProfit的；不能把候选输出或0候选当全量。记录market/borrower/observer block与输入文件line/offset/SHA、HF及状态读取块、repay/深度/原费用估计或UNKNOWN、估计净利、策略阈值、全部排除原因、quote状态/预算请求/最终sendable标记。低利润也有明确FILTERED行；缺数据/坏schema/超预算写UNKNOWN，不签发、不重算为0。

输入范围按实际已观察记录；需要241市场全监控时依B0同批在smoke收口后启用，不偷扩执行白名单。输出覆盖表区分“全部所观察HF<1”与“241市场全状态覆盖”，历史observer缺口/未索引借款人未知不补0。重复input可幂等以market+borrower+stateblock+sourceSHA/offset识别；同位置不同时块重新评估不能被去重吞掉。

集成须与原offset/checkpoint一致，输出失败fail closed不推进；崩溃恢复不得漏已判/重复装可发送。无需新增RPC，仅记录原评估所用输入与预算；保120/450/2400、1rps/429暂停600s、不改sharedguard/策略参数/S1源码。fixture持久外置、不删除/安装/联网/SSH/部署/钱包/key2。

必要实际run_loop/统一pipeline入口mock：HF<1低利润、有route/无route/许可拒/坏字段/quote超时/budgetstop、重复/跨block/重启、ledger写失败，输入漏斗计数可逐行对上；非可发送行不能进签名器。出真实stdout/exit/SHA、持久样例ledger/coverage，后验独立反例/相关S0回归。二级合前处理S0当前在途源码冲突，预授权仅S0已验管线，不动S1/observer。
