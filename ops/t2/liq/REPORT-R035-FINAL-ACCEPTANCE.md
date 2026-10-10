[DONE] R035最终候选验收完成，净scope diff已交一级审；20次尚未运行。
候选HEAD dc304739d0bab69c81c8a3e130f42d514bd72841，基线17aa2e84；验收时工作树clean，SHA逐文件复算，未合本线。
完整diff：T001/R035-FINAL-REVIEW/R035-FINAL.diff；SHA256 75212b8b34c456d71e1b2546554e74069043b53cda1ed1802208d28a6e17b7d9。
runner SHA256 a8645399e9f852e6c4a10c95ef1d8e75a98ce92658ebb2cc7a8f367519d4c690。
max20模板 SHA256 57952ba93f228533fa55f79c218977f5cab61f15b7a315ad369c9150b583d310；模板绑定真实top1证据SHA，launch账户/nonce/费用仍UNSET，禁用态。
作者51 passed in1.18s原stdout及SHA复核；父新schema tamper/main fake E2E两项实际2 passed in0.06s。
父另外独立抽核2笔signed raw原帧的hash/router/calldata与原validated同池Swap日志，2/2 PASS；证据一并归档。
独立feed reader持续到达戳/有界queue；age>50ms、seq落后>=2及ARMED前到达拒绝；reader未退出保统一锁。
ARMED预耐久并保nonce/reserve；carry/summary纳入ARMED，未发NOT_SENT_DISCARDED消解，实际UNKNOWN停。
热路径INTENT/PENDING/TRIGGER/SEND_START/ACK及BR节流走异步FIFO；fsync计数覆盖所有执行线程、排除writer；results持久化全段计时。
竞争池按G018排序top1=0x2523ca3768a80ef68d431be431b1fc092458f9c4，451816独立候选tuple；1113/1113 raw恢复，6 distinct池地址命中且6/6同池成功V3 Swap join。
main新G018 schema严格绑定源SHA/typed count/排名/独立hash/原calldata SHA和offset/日志及trusted集合；旧schema兼容，未伪造WETH/USDG。
证据阈值>=5适用于跨router-selector的独立交易总数；它证明当前calldata字节匹配proxy，未证明ABI因果或优先成交。
top2有12/1408 literal命中，仅比较证据/禁用模板，未纳入真实启动schema。本候选采用top1。
审查限制：30min历史top1仅6笔当前predicate命中，不保证900s窗口凑满20；run_timeout/UNKNOWN停止条件优先。
一级审过精确SHA后再合入、部署核SHA、更新账户费用与完整预算carry-in、预飞PASS/唯一feed，按max20和900s运行、对账报告；本轮未SSH/feed/RPC/key/真钱。
实现与验收在原luna medium 30min预算内完成；没有另派执行器，审查包不含复制的旧INBOX/一级review历史。
