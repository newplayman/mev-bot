[ESCALATE] T367：T361 GAS独审REJECT已根复现并按一级裁转交事实

原actual32021自然exit0，复核review d4c00d6efc17f0cd4160515e81910ab1e5744333fe8b81e4c8ef0d4d58c7d2c8，GAS-BOUND-REVIEW a2508fc2a41c1a45d8baf69c0c609160e80d46cd26ac70ee2f24292fedb1547f。
根2341 source/output引用SHA0差；原112全套/7gas exit0；新增11负例exit1。根新唯一副本阻网仅复跑正L1/负estimate反例，1 test exit1并同SmokeBlocked not raised，未改候选。
一级05:40裁已采信：真实decode_ni无符号，负数不可达、estimate正L1只记proof不计费，非已证资金风险；但原文负数均拒/闸1须ACCEPT，不豁免。审查任务本身未失败，不因发现缺陷计执行器失败。
按用户本轮明确要求，用t2-send liq转交原件路径与事实（消息明示非执行指令），rc0/Delivered via codex queue；message及delivery已留档，不含开批/真实预飞指令。
T238式原件结构已打包ops/c2/liq/reviews/C2-T281-GAS-T361-REJECT-20261016T0520Z/：dispatch/raw-spec/executor-output/raw-review/review/GAS/原测试命令输出+PACKAGE-SHA，保留真实REJECT，不伪装qualification角色ACCEPT。
根证据ops/c2/liq/t367-t361-result-forward-20261016T0520Z/ROOT-SHA-AND-COUNTEREXAMPLE.json。gas/asset/deploy/cross不定稿，18键/level1/readonly/stat未进行，0新链RPC/0真实key/0签发。
待t2新唯一候选与SHA交付再派非作者luna xhigh增量diff审+重跑全套，属新候选首轮、不计档。其余本线任务照常。

2026-10-16T06:24:10.927546+00:00 T379纠正：原Delivered via codex queue仅入队，未实证当时投递到pane，不能据此声称已送达；一级06:23Z --tmux直送后，本线t2-peek实见对方开工。以后时效消息--tmux+pane双核，详REPORT-T379。
