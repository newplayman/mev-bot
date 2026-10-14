[DONE] T107 2026-10-14T15:29:56.267413+00:00 lite BLOCKED 定位为核错文件/机器，事实已转 t2-c112

- t2报告 ops/t2/c112/REPORT-S1-PROBE-LITE-20261014T1340Z.md 检查的是 tools/base_liq/sender/sender.py=479aeede1dc7737bc5ecfa3cf3c24d949f3d2e79593f5ea3bd094d48f3369a10（旧harness）；本轮目标是5bdf3f465555e070c245719333c2dc402ec5ce60:ops/c2/gen/probe_lite_money.py，root git show实际SHA78c4a5f61ff451db7843ee908ea38d1ef7e8ff95136bb6ce95a8b3f278fc9102，符合用户原文。原授权代码不修改。
- stage位于实盘机ubuntu@18.188.1.151，SSH文件引用~/.ssh/aws-rh.pem；不是Mac挂载路径。正确目标 /home/ubuntu/base/c112/staging/s1-probe-lite-ua-final-lite-ua-root-stage-bo2h9hb8/ops/c2/gen/probe_lite_money.py。
- root15:28:43Z 0RPC只读SSH重新实核：target78c4、manifest65ec8399529e4f3501b89d297240a27559409a4c923457b68f1ba77053495d04，20pins全部匹配，R5used105/300余195。此次0RPC/key/sign/send；证据OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-target-path-confirm-zy16mb9y/readonly-target.stdout/exit。
- 一级15:29明确要求把两事实转给t2，是否执行由它按用户原文自核。已t2-send --tmux c112转441字符事实消息，exit0/Delivered via tmux send-keys；只有路径/SHA/原文指引，不发执行或开批命令。t2对新事实的独立核验结果仍待其回复，不能凭root核验宣称真钱已成功。
- 本轮只读看见t2本窗用户补充原文：intent前纯新鲜度失败（块差>3或header年龄>6s）允许同冻结命令合计最多3次重跑，每次R5余>=142；其它闸失败或intent后异常不重跑。转发器新BLOCKED仍指先前错文件/错机器，不当新的源码不匹配证据。二级不执行真钱，不扩该重跑授权范围。
- 固定5bdf/78c4/65ec/pins7a05/baselineec0b/expiry1792022340保持；RH第一/Base第二，observer今日停机/设计延后。当前无需修改源码或新预飞、不可为这次元数据纠偏再烧R5。

t2已确认收到事实更正；pane实际输出stage-present/78c4a5f6/65ec8399，开始按用户原文核预算/STOP/授权JSON/nonce。approval/key环境变量尚未设置只是其准备阶段状态，不将shell占位变量当部署已自动存在；是否执行仍由t2自主核验。未观察到root签发动作。
