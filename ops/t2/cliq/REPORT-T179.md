[ESCALATE] 真部署31次不够覆盖最坏情况；只够顺利路径，且发现冻结结算变量缺失。
- 依据冻结create_entrypoint.py SHA7be15403，0网络实际函数计数回放；未动预算/钱代码。
|阶段|逻辑RPC/提交次数|
|---|---:|
|CREATE准备read_preflight|8|
|锁内签前latest/canonical/nonce/余额|5–7|
|rh_official单次提交（计入一次）|1|
|回执与15块确认|q+1+2c；最少4|
|结算nonce/balance/code/owner/PM|5（scope7并非实际7）|
- 总量=20–22+q+2c；最顺23，本次T178准备15的顺路25。31最多容纳q+2c≤9，不保证长等待收尾。
- 冻结CLI默认interval=1s，真实wait_canonical假时钟回放：首轮确认4读；第30轮确认62读/61s；一直不确认62读后UNKNOWN。
- 因而默认1s路径保守完整上界8+7+1+62+5=83；不是31。上述61s含循环仅在双请求之前查60s导致的末轮越界。
- 不依赖时间推进的计数上界=8+7+1+600+5=621；600为receipt_scope/循环闸，非日常预计。加速轮询不能用83作预算依据。
- 新发现：各child scope独立计数，官方提交另计；冻结代码没有跨阶段31总闸，不可把父rpc_count当全程计数。
- 新必修：393行 bal-after_balance 中bal没有任何赋值；after_nonce正常319时精确分支反例NameError，部署可能已上链却不能结算/核code+owner。
- 该缺陷已独立AST核（bal加载1处/赋值0）+精确纯整数分支重现，未签发。请一级一并纳入用户t2窄修范围，不能无视后部署。
- 建议裁决：如保持31，须限制全阶段调用并给发送后预留/UNKNOWN收尾方案；若要覆盖默认完整最坏须显式重定预算，二级不改帽。
- T178不重跑；用户在t2授权后，新SHA用15条真实raw回放（0新RPC）+一次非作者high；本线现余31。
- 原证ROOT-T179-CREATE-LIVE-RPC-BUDGET-20261015.json，含真实冻结wait_canonical四种零网络执行计数。
