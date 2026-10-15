[ESCALATE] T211 SMOKE medium准备组件收；冻结入口的动态授权钉死问题已根证，先报一级裁，不耗真实预飞。

- 10项源SHA/AST禁删0、原87完整回归/exit0核；这只证明离线测试，未取得smoke真实CLI资格与回放PASS。
- 根反例1：encode_smoke_calldata随N/time改变，gas-plan固定calldata_sha；下一块即GAS_PLAN_BINDING_MISMATCH:calldata_sha256。资格又绑定gas_plan文件SHA，不能在不重绑资格下刷新（43–48/245–247/493–495）。
- 根反例2：cross-sender文件固定block/hash，verify强等于每轮当前头；N+1即CROSS_SENDER_LEDGER_BINDING_MISMATCH:block_number，资格也钉该文件SHA（293–297/493–495）。
- smoke当前ROLES仅independent_review（139–140），与一级15:45要求两角色不符；main无ledger/lock CLI而硬编码正式路径（503），相同CLI临时隔离方案需明确。
- 新nonce319必须新proof：用真实已settle账本+旧318proof原evaluate，确切错误DAILY_PROOF_NOT_CURRENT_OR_COVERING_NONCE（native_wei202）；未将prepare文档错报的错误名照抄。
- 请一级将动态proof改钉已审重建/规则程序、两角色及CLI隔离要求一次裁清，需钱路径改动交用户t2窄修；本线未改钱代码、不派模拟作者绕过、不消耗已知会失败的真实预飞。
- ROOT-T211有0RPC隔离反例与file:line；真实部署证/metadata可复用后更新，gas/NI/asset/cross等仍待真实输入，不能伪造PASS。
