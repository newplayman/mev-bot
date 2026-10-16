[DONE] T402-D1 CODE

目标：仅D1/G01；本报告交源码与实际输出，不作A类独立ACCEPT或生产准入判断。

基线：T386冻结g2_stage_d.rs=1faffd33f53020089dd0f762d00eb01a8e72eef8326c6d0405ba65b4c73c1726；runtime=6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14；Cargo.lock=ba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631。父清单见../../parent-baseline.sha256。旧AMD候选StageD不同；新候选按Mac冻结父源建立。

实现：新增executeArbN严格ABI解码及字段绑定，支持两腿V2/V3有限子集；canonical offset/length/padding、精确尾长、selector、方向、pool key、token闭环、fee、amount/minProfit/maxBlock/deadline/sqrtLimit/minOut均绑定；未知结构拒绝。authorize与verify_signed_tx接入语义门，保留原私有验证/额度令牌、单fdatasync、STOP/no-retry/no-fallback。候选含原冻结encoder；无改StageA原语。

黄金来源：冻结v31c encoder SHA=fa94e00f53e306afc537c51bb71c899b8c138cf071b18a78f2764fbb560d4224；源清单中g2_live_shadow预期SHA ee406d02336bae0ecd0c7c93200fea5f4613431babee1988e7d850ba380b564e（src-copy版本不匹配，按out/orig清单记录）；runtime SHA=adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4。真实unsigned历史call按实际to/selector筛选，均为输入index 6：88367970 request/response SHA e0508d22700163a5ed6bb3b12fc9eddd85c8ede23f660b35a8ee61376be60fc1 / 171fc974bad4b186ea8bf3ef906b537e8e26656a4930a4c5357ecedae49dd96d，calldata 900B SHA 776b1905ea74a4187dee401a36ba43a33cc798b916ee649bbe969375d6f3fed2；88414793 request/response SHA 5a1d0fc9168b36056e8ed6143f4d3a74b6e6a6ff2c68c4b346251f376eda5641 / 246584a601af99aa69155f21202097e8c3bc6632e15f8c59f6aa06849eb75388，calldata 932B SHA 2c7bb4e6fcfe76502926cce4a7299db5eb232098e2562df89c96405027217b0a。只保留unsigned calldata。

验证：AMD新ROOT执行，nice10/-j2/内存上限4GiB/offline。run-06 PID2642126 exit0、run-09 PID2659379 exit0：D1三个测试通过，黄金逐字段/冻结encoder重编码逐字节相同；10项合法重签语义篡改拒绝，wrong selector/offset/腿数/边界/trailing/accessList均区分拒绝；独立eth-account type2 recover通过，signed raw未落盘。run-07 PID2645122及run-08 PID2646668 exit0：两个冻结runtime方向REVM测试通过。

回归：run-14 PID2714472 exit0，11 StageD测试通过；显式skip release与两旧TLS测试（分别由D1 run-13及本机mock TLS测试覆盖）；含TempDir Drop的旧测试未跑。未宣称全套回归。

性能：release常驻1000次，run-13 PID2709800 exit0；127.0.0.1 TLS假服务、synthetic key，gate→submit_begin p50 0.925ms/p99 1.096ms/max 1.625ms；submit→ACK p50 0.116ms/p99 0.190ms；fdatasync p50 0.199ms/p99 0.313ms；1 write/submit。对应阈值通过。cold-key UNKNOWN。早期run-10/11 fixture setup失败(exit101，未到submit)；run-12计时起点含candidate构造，已由run-13修正，不用作门限结论。

限制：候选支持范围为明确子集；完整旧StageD suite未跑。T377来源目录无用户指定final_audit_v8.json，实际可见offline_audit.json；历史样本不是当前盈利证据。KEY-ZEROIZE/CRASH及D2-D4留后续。独审A类由一级只读完成；本报告不代替。未触碰ACK原件、key/wallet/真实签名/发送/部署/服务/节点。

交付：源码candidate-v1/worktree；完整D1作用补丁candidate-v1/D1.patch；父与新源SHA清单见parent-baseline.sha256及candidate-v1/NEW-MANIFEST.sha256；AMD命令原始stdout/stderr/exit/PID见amd-output/；新候选工作树git状态：未接入仓库，当前上层git仅显示evidence-20261016T074850Z未跟踪。
