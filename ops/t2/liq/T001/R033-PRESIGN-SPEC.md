TASK R033，用户一级01:05Z明确luna medium20min，只修触发热路径预签缓存；新独立CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r033-presign branch liq/r033-presign，基线729a764f（R032一级接受、代码1fa6206e）。先读本树ops/t2/liq/T001/REPORT-R032.md、r028_trigger_runner.py/r028_feed_provider.py与tests。
本任务全fake、禁真实feed/HTTP/RPC/SSH/key/真钱签名广播，不碰节点18.191.158.48/~/rh/家路由/production/systemd/cron/路由。秘密仅路径，不输出env/key/token，不删除/reset/forcepush，不改他人分支、不合根。只改scripts/liq_wsnet/r028_trigger_runner.py、必要provider deadline支持、对应tests、R033文档/配置少量字段。禁止大重构，不改R011已审代码/独立journal/选池/锁。保留max_triggers=5、run_timeout_seconds<=900及每日$1累计$3、10/16截止、唯一probe key引用/EOA、零值自转账、所有预飞SHA/预算/nonce/canonical/BR6s保护。
用户R033最新指令明确覆盖旧无触发不开key/不签的约束：允许在完整预飞/nonce/预算安全闸门通过后、等待触发之前加载获准signer并estimateGas+margin/hardcap，签下一nonce零值自转账，缓存rawbytes+expectedhash+nonce+gas+准备monotonic时间等。只有本次fake执行不读真key。触发来之前所有只读RPC/签名已经完成；触发匹配到SEND_START之间零辅助RPC、零key加载、零签名（eth_sendRawTransaction本身为目标发送，不计入禁止辅助RPC）。_choose_routes/warm_status必须核实只用已有连接本地状态，若会读RPC或warmcall要提前做，热路径不能偷藏读RPC。
缓存寿命60s，或离线准备/维护时发现baseFee+tip逼近cap，先将从未broadcast旧签名NOT_SENT_DISCARDED（按hash/nonce区分版本，无reserve/nonce锁，nonce不递增），离开触发热路径重新estimate+sign再等待新触发；不允许收到触发后发现cache过期就现场重新签并发送该触发。需要next_event用min(run_deadline,refresh_deadline)有界等待，短timeout返回noevent用于维护而不是误当run超时或provider断线重连（检查socket.timeout的现行处理）；只有run总deadline真正结束才终态no-trigger丢弃缓存。provider帧内缓存保留/无新连接锁规则不动。baseFee+tip检查在等触发前/定时维护，明确可配置逼近阈值，不能等trigger后发readRPC；超cap failclosed，不抬用户approved maxfee/gas预算cap，不无限重签/刷新。无需引入多线程模型/sidecar/process。
每次SETTLED后准备下一nonce缓存再等待；UNKNOWN发生立即停，不能刷新/丢弃broadcast过的nonce。NOT_SENT_DISCARDED只适用尚未发送cache，已发送无回执不得释放；独立journal反例验证签名刷新同nonce不同hash，不污染累计gas账本/预留。若main finally被叫时无触发/签后未发，要记NOT_SENT_DISCARDED保持可重启；已SETTLED不能finally伪造UNKNOWN。
timing明确分段：recv→match、match→send_start、send_start→ack（各route时间单列/总裁决清楚），准备RPC+签名耗时单列warm path，不能掩盖进recv→match或网络延迟。match timestamp来自provider；负/缺失时间不能max(0)悄悄掩盖为真实零ms；给局部UNKNOWN/解释，保留既有recv_to_send字段兼容。
fake tests必需：生产main同路径fake帧→目标calldata→cached send→fake receipt SETTLED；adapter记录调用顺序，触发source返回之后send_start之前任何estimate/head/nonce/basefee/warmRPC/keyload/sign调用raise，实证零辅助RPC/零签名且发送rawhash正是预签cache；无触发持缓存正常run超时NOT_SENT_DISCARDED；60s刷新同nonce先discard旧cache再准备、新签用不同hash，过期触发不能热重签；nearcap offhot触发重签或超cap failclosed；next_event refreshdeadline不误重连；broadcast异常UNKNOWN不释放不刷新；BR<6s仅EIRA；fakeclock控制无需真实60s睡眠。作者跑受影响回归/必要原90test，原stdout归档，不能只测helper旁路，不能称fake现场预飞PASS。
交付<=20行REPORT-R033.md，冻结codecommit+clean、相对729a764f完整增量diff（patch不递归包含自身）、每文件runner/provider/config SHA、原tests命令/stdout和热路径调用顺序证据；新diff给一级审，不开独立复审、不执行真预飞/冒烟。可准备审过后立即预飞→max_triggers5/run_timeout<=900→对账的自包含命令清单但不跑。配置既有R032 /Volumes/My Passport/Local-Migrations/codex-t2/r032-config/ 的SHA/证据引用，当前nonce/ETH报价/预飞证据必须现场更新后再用，不能写死旧nonce。
20min预算到时停止交成果不扩预算，完成中文t2-notify<=400字 [DONE]/[BLOCKED] 到 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify 并返回，不模型等待审查。
反造假三条禁令（原文）：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
