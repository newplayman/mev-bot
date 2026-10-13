unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
一级19:54Z S1-SMOKE-R5最高优先，代码+独立复核+一次只读预飞+授权原文须2026-10-14T00:30Z前交。t2-c112派codex gpt-6-luna high（用户指定真钱发送代码例外），本任务只写代码+mock测试，禁止签名/广播/部署/生产启停/读取钱包私钥/删除/KEY2。不要执行R4或自动接续它的真实授权。
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
BASE=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-r5-budget-20261013
独立WT由t2在BASE/wt-*创建，仅自身文件，保留所有已存在改动，不reset/删/改他人分支。三级报告实际workerPID/档位/守护。尽量21:00Z交码，留独立复核与预飞时间；不做未要求的参数改码。
必读ops/c2/gen/INBOX.md末节19:54Z，PROTOCOL末节19:49Z，ops/t2/c112/REPORT-S1-SMOKE-R4.md，ops/c2/gen/S1-SMOKE-R4-USER-AUTH-TEXT.md末节（只读，不改R4原文）。
冻结基准bd6ce2360b320a85fddbd7577b2cba6d8c68adbe：sender.py SHA822fd1382e827f3ad00e0e2e9adeb9f6240e025d2da8f7fcd661b65e8fe24dd6；prelaunch_check.py SHA3b52ef6c32740152f6d96933857b2cff4b4e436a4962583cb6bc3d56824985b3。
R4已正确BLOCKED，无签名/广播/新增RPC；R3账本198/250余52，旧profile S1-SMOKE-EXEC-R3-20261013T1352Z必须只读保留，不重置/删/借用。新profile固定S1-SMOKE-EXEC-R5-20261013T1954Z，limit300，新ledger/raw路径。配置预算相关字段可出补丁模板（不改生产）。当前所有R4配置/manifest/目标/gas/calldata/策略代码维持冻结；R5只更改预算与轮询所必须项，重新钉SHA+manifest。
1 sender.py/prelaunch_check.py支持严格授权R5 300profile及持久新ledger，不能放开任意profile/limit调高；错profile/limit/path/坏账failclosed。对旧R3禁止写，不得把不同profile初始化覆盖同路径；路径不允许R3ledger，已有不一致拒绝。
2 每笔sign_transaction之前硬闸：remaining>=单笔完整路径硬上界70+收尾保留12，82不足即不签/STOP；边界81拒82可通过检查。上界70须覆盖实际发送/receipt/15确认/trace正常/失败分支并有限poll，不把建议常量当未证明上界；不能未收尾再签下一笔。并发账本或preflight消耗后须签前重读/原子检查，不以CLI先检查代替代码闸。
3 确认深度仍15块，head/receipt轮询>=2s而非每秒，所有实际请求（失败亦计）走整机共享<=1rps免费publicnode/drpc；禁key2/新付费端点。receipt待回执上界/timeout后UNKNOWN+STOP，预算耗尽收尾UNKNOWN+STOP，不能补0/吞异常/无限重试。所有发送期calls共享同R5预算；无签前预留则拒绝签名。
4 tests真实发送入口mock签名/广播sentinel，证明budget不足0sign0send、边界82、重读消耗、收尾耗尽UNKNOWN+STOP、旧R3file字节SHA不变、R5重启续账/错误profile/错limit/初始化不覆盖R3、poll>=2s与15块，所有其他预算/fee/codehash/nonce/ledger/日闸回归完整stdout+exit。
其余sender逻辑/gasLimit200000/maxFeePerGas/fee caps/nonce策略/合约/市场/calldata/value0一律不改；B.0-2新minProfit/40%/241已批但须冒烟收口后另任务，现在不能夹带。
真实owner/nonce/余额/codehash/L1fee只读预飞由二级在新暂存新profile之后做；三级不SSH/RPC/读任何key。所有测试纯离线持久fixture外置，不TemporaryDirectory自动清理/unlink/rmtree。
交DATA/REPORT_CN.md<=40行、精确diff/SHA/blob/实际tests.stdout+exit、可复跑mockdriver/边界反例；不要提交/合ART/部署或宣独立复核已通过，二级独立审。需要修改超scope先标UNKNOWN/说明，不能暗改R4 manifest。
新SHA验收后由c2做独立复核ACCEPT+真实录制golden fixture回放+一次签前只读PASS，不等65min。R5授权原文由c2起草，只差新SHA、300profile/新ledger、R5轮次ID，窗口仍至2026-10-14T23:59Z，提交一级终审后才用户本人t2重贴；本派活不是真钱授权。

## 二级独立复核 REJECT-1（2026-10-13T20:15Z）→同任务第二质量轮
证据DATA/independent-review，由另一独立luna high实际复现，不再仅跑10专题。继续原独立作者WT，只以下窄修/测试，不部署/不SSH/RPC/签发/删除/夹带B0参数。
1 sender.py:2182新min(receipt_timeout_s,30)不限smoke，实际非smoke90s配置只跑30.15s/201calls就timeout；改成仅smoke受新poll上界，其他模式保持原配置/循环逻辑。
2 smoke确认15head立即first t0，每2s到t28只+14，t30+15已无第16次检查，实际settle_receipt入口CircuitBreaker/15head/last28s114。允许第16次head检查并相应deadline，15“块”确认深度仍不变；70路径上界重算（66<=70），receipt轮询仍>=2s，不通过mock第一次直接+15逃避。
3 validate_smoke_rpc_storage允许raw_dir无marker symlink指向R3marker目标，独立mockclient实际写入R3-target raw。解析resolved路径验证R3/三路径不交叉，不只字符串排除；prelaunch与sender统一同样防护；本地新profile init仍O_EXCL不能覆盖旧ledger。给实际请求入口0writeR3证明。
4 独立全套111项因旧R3配置期望的approved smoke fixture1error，其他通过；补齐R5相关测试配置而不是删/跳过原功能断言。全量sender测试需完整stdout/exit及实际模块列表；artifact只引用ART已有out pin，不改源码重编。KeepDir持久/no cleanup，别删fixture。
交新的4源SHA/diff与全部tests原始输出+反例翻转；同第二质量轮，不第三。预算/轮询仍原scope，具体问题已授权修；00:30Z前还需二级独立审与一次只读预飞/原文终审。真实最小交易在用户R5本人重新贴后才补，代码任务不沿R4授权自动发送。

## 一级准残余小修（2026-10-13T20:29Z，以INBOX末节实际UTC为准）
准t2-c112 codex luna high仅validate_smoke_rpc_storage≤10行实现小修：realpath大小写归一拒旧目录s1-smoke-r3-20261013与R3 profile；sender/prelaunch现已共用此helper，保持共享，勿重构别处。请相对DATA/r2-frozen/sender.py冻结基准308cf8a1…统计新增+删除实现差异，≤10，超限退回，不第三大轮。
反例DATA/independent-review-r2（不是仅symlink）：普通非symlink实际旧style目录/s1-smoke-r3-20261013/{http-requests.jsonl,raw}实际Sender.endpoint_rpc仍会写2ledger/1raw。准补同型大小写与realpath测试：0URL/0write、budget0/旧file SHA不变；原113全回归（若新增测试总数更多如实报告），本地Anvil/KeepDir不删。
允许这次一级特批的小修和回归，仍不SSH/RPC/生产/真实keys/签发/部署/付费/其他参数。其余budget/profile/70+12/16poll15块/2s不动。交baseline-vs-final exact<=10line source diff、源SHA/完整113+新增stdout/exit+mockcounter翻转，然后二级独立复核、真实只读预飞1次、新原文ESCALATE；用户须重新贴R5原文才真钱，R4不续跑。
