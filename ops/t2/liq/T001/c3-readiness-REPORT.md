[DONE] C3阶段三离线操作器MVP交付；真钱READY=否
快照：2026-10-09 09:50Z；worktree wt-liq-l1-c3 / branch liq/l1-c3；HEAD a30666e970af2fe38bb7ae85a1d30f748271f9b7，clean，无D/staged删除。
阶段三提交：ec4c4675 Add gated LiqWsNet operator runtime；af107727 Persist RPC fallback target observations；a30666e9 Test operator stop before and after dispatch；基于阶段二bb7d1013与父base a01c1a6。
本批只改本worktree新增 operator.py/operator_rpc.py 及两份独立fake测试；未碰timer/C2工作树、合约树、父分支。
验证：`python3 -m py_compile bot/liq_wsnet/operator.py bot/liq_wsnet/operator_rpc.py tests/test_liq_wsnet_operator.py tests/test_liq_wsnet_operator_rpc.py` 成功。
验证：`pytest -q tests/test_liq_wsnet_operator.py tests/test_liq_wsnet_operator_rpc.py tests/test_liq_wsnet_cashflow.py tests/test_liq_wsnet_plan.py` → 23 passed。
验证：`git diff --cached --check`通过；提交后`git status --short --branch`仅`## liq/l1-c3`。
Fake覆盖包括：实际签名hash规范化、due前零发送/过窗拒发、合同CandidateAttempted发出地址及borrower/tx/block匹配、回执from/to/hash/status/费用、unknown receipt不重发/恢复闭合、LIVE_STOP前/后窗口行为、持久多EOA nonce与预算隔离。
RPC fake覆盖：pool必须VERIFIED且chain4663、每endpoint 0<rps≤5、429只读轮换、bad method禁用、25秒模拟延迟受10秒timeout参数约束且不轮换、共享文件限速时钟门、send auth拒伪造对象、BlockRazor保持禁用。
RH Alchemy备用要求pool配置明示RH支持与ENV URL、fallback占比目标<10%；计数跨进程持久并记录超目标事件，默认目标告警/记录而非硬拒绝，可由reviewed配置启用breaker。Feed/WebSocket未纳入。
send路径不在CLI暴露：operator要求C1/C2/一级文件引用与sha、manifest到期/美元基准/limits、实时LIVE_STOP、完整preflight与K/budget/journal；只有同一进程prepare得到的attempt可dispatch，signature bytes不持久化。
receipt恢复只查询已知hash，未知/超时不重签/不重发；tx outcome UNKNOWN会占用executor与event reservation，阻止复用；若send返回不确定，需手工或recover确认。
费用：native ETH实际wei从receipt计；包含时美元报价不被伪称实际值，actual_fee_usd始终UNKNOWN_AT_INCLUSION；日美元预算按签名前最坏gas quote全额保守占用；毛/净利润保持UNKNOWN。
RPC/SSH/公网访问=0；本轮真实key读取=0、签名/发送/广播=0。签名仅在fake测试中由内存固定测试账户产生，不输出私钥。
现有`cli.py:280-285`仍在读key前拒绝`--real`；`safety.py:168-170`仍恒拒绝旧广播入口。新operator虽有用户运行时send adapter，但尚未接入可运行CLI/服务入口，不可称真钱发送已就绪。
池配置未确认/文件未见，适配器没有默认URL且无VERIFIED pool会fail closed；不能据此宣称官方RPC实测或RH chain预检通过。
BlockRazor官方材料仅说明Transaction Sending支持RH，未核实RH专属endpoint、method、auth/token header/ENV位置及5RPS；适配器继续disabled，见https://docs.blockrazor.io/transaction-submission/transaction-sending 与 https://www.blockrazor.io/support/。待一级裁决/官方证据，不把单官方RPC MVP算作完整BlockRazor+官方双路径C3。
安全信任边界：approval/pool状态与证据hash由用户/一级提供；本地模块检查结构、hash和文件内容，但未实现Level1签名者公钥认证，也未独立验证pool配置来源；当前不能自行生成或伪造PASS输入。
C1/C2与一级批准尚未在本报告证明；预算gas、真实owner/executor余额/nonce和runtime链上hash均未核实；真实USD报价及receipt inclusion报价时间不可推断。
下一步：父做独立资金路径high review；父/一级提供可验证RH pool与Level1批准验证规则，接入受控用户入口并做fake/本地测试；再依序满足C1、C2、一级最终批准。用户部署/充值/启动命令仍仅保留原unsigned plan草稿，不发布真钱执行命令。
历史阶段二彩排：Anvil 127.0.0.1:18767、chain4663；本机部署并回读owner/executorCount/executors/runtime hash成功，随后两笔0.01 ETH funding receipt=1；gas estimate 2,707,135仅Anvil值，节点已停。stdout JSON SHA-256 `2ac3e0c358ffae9a119e02560681525f47588e3b9ecababa6e2ee21dfb89c6b5`；receipts SHA-256 `ebebfe194baea1f42a651d73fb51ed81bdf374d653d9820afe8474051dfefd39`；不推断RH gas/链状态。
unsigned计划命令：`python3 -m bot.liq_wsnet.plan --plan tests/fixtures/liq_c3_synthetic_plan.json --artifact '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-contract/liq-foundry/build/LiqWsNet.sol/LiqWsNet.json'`；只读artifact并输出OFFLINE_REVIEW_ONLY，无网络/签名/广播。
