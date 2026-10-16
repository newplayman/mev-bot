[DONE] T361 | 独立审查交付；GAS 裁决=REJECT。
任务：T281 GAS money-path 非作者独审第1轮；执行模型=gpt-6-luna effort=xhigh，controller dispatch 实际PID=32021。
作者=01a13b70-334d-7e31-b459-41195823c178；reviewer=derived:sha256:8e728642788dceb68f72ba879441d1f18d93ce0216d08bbfed579c1b2ac5a48a（derived，不是模型UUID；来源=ROOT路径、dispatch SHA、start_utc、actual_pid、任务ID的SHA256）。
判据导出的审查裁决为 REJECT；未通过判据数=1；标识=positive_l1_negative_estimate_rejected。
负结论可接受，甚至预期；未按作者预写 verdict 放行。授权范围仅五自闸第1项；闸1已审，闸2-5未运行。
T281 manifest SHA256=5702cda1f8305717359721952337e70d225935a1c52ee3864b18461d08c25265（85项）；T045 baseline SHA256=6462c8078f7eb1c8b2af2d297ffbbf85d31cebe18458bbbc431ab4730fa40788仅作基线。主副本85项manifest+40项support输入钉住；SHA差异数=0，测试前后候选85项未变=True。
T281-NARROW-DIFF.patch SHA256=4c1a0c6d3cf6102a885415188e8794d0d5cf850f10e508f6b663451d2a80d475；全文5个变更文件逐hunk核对，非空增删行对比相等=True，未加前缀空上下文行=17，tests/test_early_smoke.py空行序列差异数=1。
GAS request六项均有file:line及原证记录于review.json；unchanged_files SHA差异数=0。
T266原始RPC req/resp独立核4对：ID匹配数=4；原字节SHA、参数和结果见gas-source-check.json及raw-review.json。
T266链ID=4663；block=89502850；header baseFee=21706000 wei；NodeInterface selector=0x77d488a2，return=96B，tuple=[0, 21722000, 0]，NI baseFee-header差=16000 wei。
T266 calldata=22520 gas intrinsic；simulateV1 gasUsed=32779含intrinsic，all-in=32779；未重复加intrinsic。
T269 EOA value=0/data=0x 控制 gasUsed=21000；signed=False，sent=False；stdout SHA=195e25dd880a351148f636bbe402f3e292a4fa4c0e4f75978d83e1024a4573f1，summary SHA=2c6b0a45992bd1472a422b880729143918e5bda670a5078ac6357f15d9202ceb。
上限=120000 gas；gasLimit=156000；3×header maxFee=65118000 wei；按上限成本=10158408000000 wei；smoke/create/day/envelope成本余量=19841592000000/289841592000000/989841592000000/1989841592000000 wei；native floor=400000000000000 wei（未读取余额）。
低L1正例要求chain=4663、ABI verified、[0,positive NI baseFee,0]与正header路径；0 gas但estimate>0、header fee 0/负/bool/missing、NI缺失/错误/ABI错/负/bool负例分别通过隔离拒绝测试。
额外反例：positive L1 gas=1、NI baseFee=header=21706000、NI l1_base_fee_estimate=-1；n=1标DEGENERATE并排除聚合，但作为确定性反例保留；重跑观察：AssertionError: SmokeBlocked not raised。
全套复跑 exit=0：Ran 112 tests；gas专项 exit=0：Ran 7 tests。补充负例预扫后复跑 exit=1：Ran 11，10项通过/1项失败；峰值采样RSS=42496 KiB。
另有一次补充脚本包装器错误（exit=1，self.case.es 属性错误），不作候选行为证据；修正后extra2/extra3均复现同一候选缺口。
静态安全扫描脚本数=20，删除/自动清理命中=0，宽进程查询命中=0；5处urllib调用点属候选live路径，socket guard阻断子进程网络尝试。真实HTTP/RPC/feed/WS连接数=0。
实际签名=0、发送=0；测试记录 signer/send/network flags=0/0/0. 未读真实key，未创建18键qualification ACCEPT，未改候选/生产文件。
F3 ledger rebuild 48条硬上限未改（native_ledger_rebuild.py:13-15,58）；当前只停在闸1。
GAS-BOUND-REVIEW.json verdict=REJECT（static fields按GasPlan schema；未伪造MOCK_ACCEPT）。
交付：raw-review.json、review.json、REPORT.md、executor-output.txt、GAS-BOUND-REVIEW.json、diff-full.txt、SHA manifest及测试stdout/stderr/exit/command记录。
