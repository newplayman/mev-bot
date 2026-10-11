[BLOCKED] R045i首轮FAIL；按v2派flash-high。
- 90cdf877：根14testsPASS，fullreplay原计数一致11808legs/11785matched/23candidate；但分母未获验收，代码未合入。
- 根missingTransfer反例仍2候选；malformedTransfer只计警告后仍2候选，缺证误当gross0。
- 原样例3条含2同tx腿；原Swapwords与gas核对PASS，但零Transfer两腿应UNKNOWN；+1raw偏离无法证明rounding/fee。
- 机制报告写死，歧义单位131 vs173混用，ratio denom0写0，报告错路径；需production pipeline改正。
- high PID53332，独立guard53333；截止2026-10-11T01:11:09.107698+00:00；新外置out、45min、offline0RPC。
- 必修：缺证/畸形排除、同tx歧义、动态单位/机制、3distinct raw案例、fake报告隔离、完整gaps，交新SHA。
- R044C最高优先级继续，原窗口/20000元素上限不变。
- 证据：T001/R045i-ROOT-REJECTION.json、HIGH-SPEC.md、HIGH-DISPATCH.json。
