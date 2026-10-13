[DONE] medium42208第一轮已验：原39测试通过，但核心真成交/分母/预算反例驳回，不接受裁决引擎。

实际源码4c5eb24b3776b8bc7f2d8d8fdac4f276ec29c87b，报告a9de4bb8；工具1138行、tests463行，WT只任务spec未跟踪，无资金/生产改动。
二级完整复跑原39tests PASS，原输出与反例保存 codex-t2/c2liq/rh-r2-capture-verdict-20261014/{c2-tests.log,c2-counterexamples.json}。
反例1：无独立canonical receipts，只raw自报status1 -> ADMITTED/CONFIRMED、certified_executable=true、r=1与CERTIFIED_VALID；没有全窗口覆盖、borrowcap/minProfit/quotehash/native腿证明。
反例2：is_reorg=true -> admission UNKNOWN但confirmation被覆成CONFIRMED，仍计1fill、r=1；compute_capture_rate忽略admission/重组/重复资格。
反例3：未知gas与epoch缺失 ->任意保留$0.05，预算不超标；不能当已证预算合规。源码AB拿node裸借款额更大或两臂总净不同当优势，非有证可比暴露。
因此“独立准入/全覆盖外推/已证节点优势”不成立，不合入生产/不拿fixture KEEP/CLOSE用于节点裁决；收入/真实r/node优势 UNKNOWN。
已按同任务首轮质量失败升agy flash-high55197，20min至17:40Z，退出guard63640/deadline63648；聚焦canonical/去重/分母/AB/UNKNOWN预算，原缺证保留。不属于断线回退；第二轮后按协议部分收口，不无限第三轮。
