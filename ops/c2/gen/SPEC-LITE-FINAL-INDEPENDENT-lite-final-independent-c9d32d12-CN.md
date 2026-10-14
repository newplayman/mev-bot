unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
默认agy gemini-3.8-flash-medium独立最终只读审查，真发送码不许你改；WT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/wt-probe-lite-money-b206f73f finalcommit 541cea3327556d0080c6cb09b7a28224556e3387，3pins已FINAL_READY。OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-final-independent-c9d32d12，仅新OUT写/open x/mkdtemp留存；不SSH/HTTP/RPC/key/签名/发送/git/其他source修改，不后台，300MB/15min内。每tool显式cwd=authorWT，禁止默认root里那份错误未追踪旧lite source，不要读错树并把输出当此SHA。
scope只lite已部署健康早退固定calldata，与R10 harness不同且不import旧sender/prelaunch。旧R5 work无费用账，本轮使用新unique gas账、当次nonce latest=pending=基线1才首次初始化0；root dry不得建gas账，只proposal；原R5计数87/300余213/不reset/start142/sign82，root真实dry后164出文闸。
第一时间AST/rg防删与3SHA/commit/sourceclean。141物理行有约25多句分号的可读性残余，按根spec不得冒全150简洁PASS；分别列真实物理/AST语句/多句数，行为安全独立审。不因为格式问题省略真正资金风险。两个大轮后残余是否接受由二级/一级处理，不自动修源码/第三码轮。
作者新8回归raw需按文件SHA/8tests exit0核，可抽跑必要case而不重复所有42s若无必要：运行所有mock均外置fakefiles，禁止真实key；需要检查mock用真实早/late/final而不是patch prepare欺骗。fake clock物理1.15/Base2s推进actual16dry/20mockexecute；wrongFEED已40hex/正确checksum、updatedAt1230官方1200+30（官方rootRDD raw路径 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/probe-lite-baseline-stageprep-a27cfc7f/ROOT-CHAINLINK-HEARTBEAT.json），main parse_args。
必须真实反例/源码file:line：nonce1vs2/gas账坏或pending/无账不能默认0绕baseline、stop在签前最后一步读取而非仅early、codehashKeccak/owner/目标calldata/pins/firstproof、value0/type2/gas200k/正确实际tx不会sign旧q、ETHUSD8decimals/positive/update age/L1未知/fee负数NaN/bool/单.03合计<.10/day4/bal40/tx<=3；false/无flag/SHA/过期/不同source/pins envelope不能进入key/execute，第二次auth在intent前；R5坏state/保留82/300/hard used不减，串行HTTP使用冻结529guard/nativepause且排队后物理间隔1.05阈值是否仍稳，需要自己的spy而不是光test日志字面量。
最后head+健康revertselector当前块+canonical+nonce+最新head时间闸，rawlag<=3只是源码条件，保守签时lag(head年龄+RPC返回后key/签/广播补睡)仍<=5? final到真正sign之间的auth/fsync/key/sign/sleep可能耗时，特别slowkey/ledger/auth延迟反例；若能越5block必须REJECT。root真dry若lag>=4须先报一级；不能拿mock节点timestamp当network。
收尾路径：15深度是已真的达到才可声称15，否则UNKNOWN；金额先记真gas*egp+l1不可丢，收据hash/status0/gas<130000/canonical/nonce余额收尾，未满足健康selector原因可UNKNOWN+STOP但代码不能虚称PASS；当前source始终收尾UNKNOWN阻止复批需列，不能把它当无钱成功发送演练。RPC总数按真实early/final/重试/多笔/确认双轮头+收据算，原baseline59上界已root拒（漏ETHUSD/多笔准备/确认head）。mock签名/发送分别列，真次数0仅由hook实测得，不字面量造结论。
交REPORT.md/RESULT.json/你的actualcounter脚本stdout/exit/SHA+风险矩阵，整体ACCEPT_OFFLINE或PARTIAL/REJECT都可，真实新机dry仍UNKNOWN。不要修改作者code，若数值退化标DEGENERATE，不开钱批。14:35Z硬交。
