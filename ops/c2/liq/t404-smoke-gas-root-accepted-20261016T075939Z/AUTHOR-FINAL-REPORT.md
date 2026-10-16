[DONE] T393 T361 第二轮非作者 GasPlan 闸1独审——最终汇总
判据 6/6 满足；闸1 verdict=ACCEPT；未满足项=[]。该 verdict 不是资金、签名、发送或部署授权。
身份：作者 01a13b70-334d-7e31-b459-41195823c178；复核 01a1438d-8757-7c31-867d-a8edf56bc7f4；模型 gpt-6-luna effort xhigh；实际 PID 74750（来自本任务 dispatch.json）。
源码：manifest 85/85 SHA+size匹配；指定pin 9/9；AUTH 5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b=5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b。
基线diff 6个路径：GAS-REVIEW-REQUEST-T281.json, SOURCE-MANIFEST-T045-FINAL.json, early-smoke-config.json, early_smoke.py, gas-plan.template.json, tests/test_early_smoke.py.
raw抽核：T266 5对、T269 3对；核了SHA、ID、参数摘要、结果；chainId=4663。
NodeInterface selector 0x77d488a2；response 96B；uint64,uint256,uint256=[0, 21722000, 0]；latest header baseFee=21706000 wei；NI baseFee差=16000 wei。
费用：上界 120000 gas；limit 156000；3×latest maxFee 65118000 wei；上界cost 10158408000000 wei；floor 400000000000000 wei。
帽余量：smoke 19841592000000、create 289841592000000、day 989841592000000、envelope 1989841592000000 wei；floor+cost 410158408000000 wei。
intrinsic=22520 gas，calldata 220 zero/40 nonzero bytes；simulate gas 32779已含intrinsic，未二算。
测试最终rc：全套 0/112；聚焦 0/7；旧11负例 0/11。修前同调用未拒绝，修后 `NODE_INTERFACE_VALUE_UNKNOWN` 拒绝。
时序偏差：首轮全套先于37项支持输入齐备运行，rc=1、Ran=[112]、ERROR行=18；补齐SHA匹配 37/37 后复跑112项rc=0。
资源：最终全套 43904 KiB；聚焦 39280 KiB；11负例 41920 KiB。
原主报告RSS字段写成None，R1补记将首轮errors误记0；R2补记按原始命令字段及18条ERROR行更正，均未改写旧原件。
T380旧REJECT保留；3项参数摘要差异已由排序/插入顺序JSON两种SHA复算解释，raw req/resp SHA与ID逐项相同。
退化：每来源/方法n=1标DEGENERATE，排除统计总判；8档只作逐条SHA/ID/参数/结果核验；n=112是测试数，不是收益样本。
安全：删除/替换0命中；宽进程查询0；签名正文输出0；外网守卫事件0；测试RSS均低于300000KiB。
candidate request仍为 PENDING_NONAUTHOR_HIGH_REVIEW，gas-plan review SHA仍为 None；这是本轮独审未集成状态，不扩展判决范围。
未读余额、未做RPC；未读取密钥或签名原文；未签名、发送、部署、启停服务、开feed或WS。
工具路径偏差已记录：首份复核器误写worktree顶层且保留未运行；4份语法错误中间草稿未运行；最终复核器位于ROOT并先扫描后执行。
主交付 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t393-smoke-independent-r2-20261016T071147Z/evidence-20261016T071147Z/deliverable-20261016T071147Z；补记R2 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t393-smoke-independent-r2-20261016T071147Z/evidence-20261016T071147Z/addendum-r2-20261016T071147Z/REPORT-T393-ADDENDUM-R2.md。
SHA清单：主 6468bf19186d61cde53ba5387c8a33c3936c1325cf2158ae217d23ae3e6728c5；扩展R1 07fd2a6b451b0fda27257b047e9e0602a58622b9548f92a512985c835472be51；扩展R2 37f8eac4f39c4cbd8518905a2ce0d0718524f13f45cc044d2e36713397717454。
结论为负是可接受、甚至预期的结果，不要粉饰；后续18键/一级/只读预飞仍独立审。
