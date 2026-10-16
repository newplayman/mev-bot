[DONE] T380：T361 negative-NI 首轮非作者 gas 独立审查
追加更正版；REPORT.md 原件保留，原始 params SHA 聚合以本版与 review-final.json 更正。
判决=REJECT；失败判据数=4/11；负结论为本轮可接受、甚至预期的结果，按实据保留。
执行器：codex gpt-6-luna effort=xhigh；PID=49570；reviewer_uuid=01a14377-3f9a-74e3-b3d6-47268306c798；returncode=0；dispatch SHA256=4c30c949de43c3636ff6b7ee53d2080a0bd3ff1341a3d8f4ffcefcf8396eeafd；output SHA256=87c2864dad5ee3b04eb2ffd0d9daf837635a7a3e0ebefea4f50a223839ac0cfb
身份：author_uuid=01a13b70-334d-7e31-b459-41195823c178；reviewer_uuid 与作者不同=True；候选作者报告存在=False。
源 pin：manifest 85/85 原件和副本匹配；9 个显式 pin 9/9。
代码 diff：manifest 内变更 5 项；行为 diff 为源码 +1 行、测试 +2 行；清单外路径 6 项，未解释路径 0 项。
要求项状态：6 项；PASS=3，PASS_CAPTURE_ONLY=1，PARTIAL=2。完整 file:line、证据 SHA 与逐项判断见 review-final.json；初版 review.json 保留原字节。
原始 RPC 抽核：T266 5 对；原始 request/response SHA、原始 params span SHA、id、结果与记录数字全匹配=True；链 ID=4663；逐对值见 review-final.json。
ABI/NI：selector=0x77d488a2；return=96 bytes；tuple=uint64,uint256,uint256；words=[0, 21722000, 0]；NI baseFee-header baseFee=16000 wei。
正 L1 断言：units=1；NI/header baseFee=21706000/21706000 wei；差=0 wei。
模拟：calldata=260 bytes（zero=220, nonzero=40）；gasUsed=32779；重算 intrinsic=22520；NI L1 gas=0；all-in=32779；算式判定=True。
费用：upper=120000 gas，observed=32779，差=87221；limit=156000（比 upper 多 36000）；header baseFee=21706000 wei，maxFee=65118000 wei/gas，cost cap=10158408000000 wei。
费用帽剩余：smoke 19841592000000 wei；create 289841592000000；day 989841592000000；envelope 1989841592000000；floor+cost=410158408000000 wei。
实际余额未观察；所需 floor+估算成本=410158408000000 wei，故余额门槛无法核实。
测试：full 112 项 rc=1、errors=7；focused 7 项 rc=0；旧负例 11 项 rc=0。
全套缺口：112 项中 errors=7；缺失 auth draft 在 stderr 命中=True；未读取原件、未用占位绕过。
修复核验：旧 stderr 出现 SmokeBlocked not raised=True；当前同负估算断言包含于 11 项且命令 rc=0。
gas plan 实校：review provenance verified=True；verdict=REJECT；GasPlan stop=GAS_BOUND_REVIEW_NOT_TRUSTED_ACCEPT；commit=1f06cfcd3a5a98bee9f4ad5b751f7272beb197d5。
退化项：6 项逐项标 DEGENERATE；n=1 原始 RPC/T269 和单例反例不参加统计合判；测试函数不当独立总体样本。
安全：网络 sandbox deny in/out；本任务无 RPC/feed/WS、key、签名、广播、部署或服务操作；测试峰值 RSS 分别见 commands/*.json。
附件：raw-review.json、review.json、GAS-BOUND-REVIEW.json、diff-full.txt、source-pin-recalculation.json、raw-reqresp-spotchecks.json、commands/。
SHA256 清单：sha256-manifest-v2.json 覆盖 ROOT 内源/输入/输出常规文件；其 companion 给出该清单 SHA。
更正记录：review-correction-01.json；本轮 GAS verdict 未因 params digest 更正而变化。
