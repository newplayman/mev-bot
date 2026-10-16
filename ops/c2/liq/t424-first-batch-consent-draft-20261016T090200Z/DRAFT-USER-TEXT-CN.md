[DRAFT / NOT READY / 不交用户] RH普通池首批小额授权原文草稿

本文件不是授权，当前不执行；仅供一级审。批准代码SHA、wei日帽/回滚帽和前置证据未齐，均待定稿。

拟请用户在t2-liq本人贴的范围：沿R2原窗口(至2026-10-21T19:38:20Z)、chain4663、既有PROBE-LITE EOA与0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe，不部署，value=0，零本金闪电贷，仅已审普通V2/V3无税路线；真实套利尝试最多20笔，早退落位探针最多20笔，含失败/UNKNOWN计数，重启不清零、不自动补发。

全部前置齐才可进入本批：
1. 用户此前单笔SMOKE已上链且完成原文对账、报告submit RTT和实费。
2. 经一级接收的v3.1d只读影子6h，至少3条非税、扣真实gas净正would-send；如截断仍≥50%，不得把零候选当无机会。
3. POSTHOC-lite对这些候选在N-1/from=owner/minProfit=1真实合约只读重放，复核通过率≥70%；缺项UNKNOWN计入总数，不挑样本；eth_call不返回事件时不伪造利润事件。
4. 最小sender冻结SHA/manifest已定，非作者复核ACCEPT，实盘同CLI readonly到签前PASS，一级终审ACCEPT；新SHA未经以上核不得启用。

批内逐笔：只走已审rh_official、显式UA、8000ms、无重试无回退；maxBlock=N+1、签前nonce/余额/baseFee/canonical/套利新鲜闸齐；gas估算含L1，gasLimit=ceil(实测gas×1.3)，maxFee≤3×签前baseFee；链上minProfit≥该笔最大gas费+R2固定余量2e13 WETH wei；token税UNKNOWN/有税、hook/V4未验证路线拒。

预算：UTC日gas≤$2，最终必须同时列批准的原生wei日帽与换算依据，签发只执行整数wei闸，不钉会过期的某次报价SHA。建议以4e14 wei/日为一级审议起点(ETH参考≤$5000时≤$2)，当前参考价未核，不能据此开批；若一级不同意此预算表达，定稿前修原文而不是运行时放宽。累计/R2上限、余额底线4e14 wei、其他资金帽照承接且取较小者；早退探针每笔≤3e13 wei。新美元预算不得重置R2已花70145101650000 wei或各日实费。

全程生产钱包flock、跨sender账本、host提交预算；广播前登记意图与持久尝试数；UNKNOWN或真实净亏1次停，连续10回滚或UTC日回滚gas>$1(须定稿对应wei帽)停，PERMANENT_STOP/用户停令即停。回执有界轮询、15确认、规范链/合约代码/owner/事件/余额差/gas逐项收尾；任何不一致UNKNOWN，不重发，由只读对账解决。

本草稿尚缺：SMOKE上链证据、v31d冻结SHA及6h数据、POSTHOC-lite与sender交付SHA/复核/真readonly、$2/$1对应wei帽与认可换算。不会把本文件或占位SHA发给用户贴。
