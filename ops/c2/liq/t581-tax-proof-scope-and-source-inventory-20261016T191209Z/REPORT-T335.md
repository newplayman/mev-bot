[ESCALATE] T335：T332 R2真实转账上下文数据初验，未形成生产税证

根核review内9pin SHA全同；223 RPC请求响应SHA/id全同，96 eth_simulateV1的五call全status1，借方=贷方=指定amount96/96，matrix96行对原响应差0。18同路径纯函数测试封网复跑exit0，原件在ops/c2/liq/t335-tax-r2-intake-20261016T020831Z。
真实历史N−1=89679510/517/518/521：执行器getCode逐点14231B SHAadc63869全同；池/token/implementation亦有同块原读。只接收此新scope代码存在证，不把旧88338270无代码实验洗成有效。
边界TOKEN_TRANSFER_CONTEXT_ONLY：顶级合约from令tx.origin与生产EOA不同、未走pool.swap/完整callback；96零损耗不推出生产零税、更不覆盖全宇宙。旧T326四真实call已回滚/旧would全作废，不能以“依赖T326”误称资金闸将过。
金额限制：四块复用tier2 WETH17005012252089493、USDG41514000；首候选USDG实际41513352，其余候选WETH/中间币量不同。测到三离散点非各候选exact量/连续金额区间。后续只消费精确token/pool/代码/块/金额scope，不全局zero注册。
源码可复用性仍待核：实际循环未传helper的expected_block/actual_block/code_length，18反例对这些optional参的测试不能证明接线；balance查询失败回0等缺口交非作者终轮，未重跑联网脚本。作者review角色Executor&Auditor属自检，不冒独审。
第二轮(最后一轮)非作者T336已实际起agy2 gemini-3.8-flash high PID94452，specSHAc90fa890c45a339be35ae97324f48a5c80c94351ed2b0b9a91a45a2e3a296d5f，0新RPC/0SSH，只核冻结数据/同路径反例；若仍有分歧报一级，不第三轮。
其他在途T333缺状态R2 actual84013；影子保持STOP，不重复一级现S影子v2作者，不发送。
