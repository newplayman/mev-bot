[DONE] T098 — 11:40 gas竞价与11:50 Sui闸门已并行派；Suilend原交付有限核后补净额
UTC 2026-10-11T11:31:10.924302+00:00；INBOX11:40文档补充/11:50三闸门已逐项实读。
- NG_GAS lunamedium，executor3691/runner3688/watcher3689实际ps核；截止2026-10-11T12:28:05.491279+00:00。
- NG_GATE lunamedium，executor7062/runner7059/watcher7060实际ps核；截止2026-10-11T12:30:15.630024+00:00。
- NG1 lunahigh，executor6870/runner6865/watcher6866实际ps核；截止2026-10-11T12:30:15.630024+00:00。
- NG_GAS独立新题：Suilend/NAVI逐unique tx实际GasPrice/所属epoch RGP倍数分布，≥5x等桶、40checkpoint样本同协议/同仓位失败竞争者；Checkpoint不等commit，gasCost不等GasPrice。
- NG_GATE独立新题：历史仓位HF首次<1→清算checkpoint、Pyth update先后/推送者地址数/比例、官方自营bot地址归属；无法重建延迟UNKNOWN，不用价格更新时间替代触发。
- 首轮NG1已实际10:31:30Z rc0，source7852f268；root实际7tests OK，4rawseq6/41/42/44 SHA核；旧两碰撞记录剔除，不宣称原manifest全部有效。
- NG1只核event bonus账本部分：40/320gas、3owner流向核发现sender非受益人；完整净额/flashfee/换汇滑点/失败费未知，升high一次经济补齐。
- NG1high独立补剩余gasSummary/真实受益人/flashfee/逐笔bonus价格、每日/trim；不重复NG_GAS gasPrice/RGP或NG_GATE历史触发查询。
- sharedGraphQL预算NG2 0.4+NH三0.15+NG_GAS0.2+NG_GATE0.1+NG1high0.15合计≤1rps，各一inflight/请求含retryledger；后续并发必须守合计。
- 一级文档bonus5%/closefactor/DeepBook0fee/Sui gas排序均为待核背景；历史链参数/实际fee/tx路径与静态文档分开，不把所有闪贷当0fee。
- 真分子=bonus−gas−抵押品换汇滑点−flashfee，trim日净×逐对份额≥50day；未证费用向量保留UNKNOWN，当前参数情景不足放行真历史净额。
- 每成功一笔的失败liquidate比由NG_GAS计并报确认同仓位/仅同协议/未知范围；不能拿全部失败tx冒充竞争者，也不以未覆盖0作无竞价。
- 仅三闸门只读证据；成立后只写7day readonly HF/Pyth影子SPEC交一级，不自行启动，无Move/PTB真实交易代码。
- 三规格均反造假原文/≥3rawSHA/实测tests；新增各自独立raw路径，原文件原位编辑，无Delete File。
- NH/NI五题、NAVI当前澄清、NC/ND/NE既定脚本不变；派后结束不轮询。
