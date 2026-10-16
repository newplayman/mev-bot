[DONE] T334：一级T326裁决登记完成，事后真实合约验证列部署前必过闸

一级已将编码修复、冻结真实合约字节码离线验证、实测gas入利润闸并入现影子v2作者。本线不重复派、不改原作者冻结源码；旧影子保持STOP。
G2 A/B/C此前所有would-send可成交/收益结论一律作废；签名→桩ACK原始性能证可保留，但不得标真实执行通过。
根核T326 18源pin全同，最终23RPC req/resp SHA全同，非trace响应id全同；8次前缀simulate末call全status0x0，四组900B calldata SHA与原影子4/4同，四条第二腿venue2/poolKey长0；真实合约_runLeg在V2 abi.decode(uint24)需32B。
N89679511/518/519/522：full-prefix gas分别302531/302507/302507/302532；trace执行指令差约275663–275664与RPC gas口径不同，不能混作同一项。按原请求N头fee计算 localgross−executiongas×basefee 分别−2987670237410/−3078600011705/−3109263629841/−1749941516946 wei，尚未计L1及安全余量，已均负。
第4条post-trigger prefix先报MIN_OUT，full-prefix为空回滚；四条都有空V2 poolKey结构阻断，但不把4个所有前缀的首失败点都写成同一位置。
作者exactgross=0/error100%/floor=localgross写死不收；REVERT无成功ArbExecutedN，exactgross与quote准确度误差UNKNOWN，不纳准确度分母、不计收益。未解决ArbOS前缀系统语义，负编码结论可用，不作完整同状态报价正证明。
原review由同一作者73089生成，所谓independent-cross-verification不是独立非作者，本次独立抽核主体为c2；无新RPC/测试/签发。
准入清单新增：最终二进制实际编码→相同真实runtime→绑定原块前缀/identity→成功事件与余额→成功路径含L1 gas费用→利润/税/准确度闸→非作者复核与root原raw，缺任项BLOCKED。
机器闸与作废登记见 ops/c2/liq/t334-posthoc-required-gate-20261016T020144Z/DEPLOYMENT-GATE.json、INVALIDATED-WOULD-SEND-REGISTER.json。
本次root初版ABI tuple offset/fee字段读取错误已保全并由ROOT-T326-RAW-CHECK-v2.json显式取代，以v2为准，原始worker材料完全未改。
T332税/T333历史缺状态R2研究仍按已授权独立范围在途，不从作废would-send领取任何生产放行；后续补齐仅组件，不自动重算旧阳性。
