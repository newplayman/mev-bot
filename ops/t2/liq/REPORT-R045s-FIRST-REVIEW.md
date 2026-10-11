[BLOCKED] R045s d27b5285首验，未合
1. 原执行器04:48:35Z exit0，根2 passed(0.06s)，全量八产物与冻结commit SHA同；真实未知32763log/8715tx/2377组可复现，非协议/收益。
2. 根production反例：receipt txA内txB日志仍计unknown_success1/success1，缺tid==receipt.tx，需整笔隔离0。
3. raw3邻居定位误用transactionIndex比较logIndex；coverage在坏topic整tx隔离前计算，需最终分母重算。
4. 报告dedup40183误写成功撤回，真实success24746/failed15437；补每组n<3退化标记和声明catalogue有限范围。
5. 原medium原预算小返修PID55800/独立guard55801至05:15:23Z，0RPC，不升级；F实际单次已停止，无新线上任务。
