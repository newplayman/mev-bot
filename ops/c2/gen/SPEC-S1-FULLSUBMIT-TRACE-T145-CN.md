unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录仅 tempfile.mkdtemp(dir=OUT)，禁止 TemporaryDirectory，旧产物和源码全只读。

任务T145：冻结56d57dd9的实际完整_submit_fast请求预算与健康检查后时序证据。只读审计/局部前台probe，非真钱代码修改；executor agy gemini-3.8-flash-medium。六分钟内交付，不能全覆盖就PARTIAL/UNKNOWN，禁止后台作业/全盘扫描。
CWD /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-atomic-fresh-code-i8qa1fb3/worktree
OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-fullsubmit-call-trace-qv497dtr
只允许写OUT；所有cache/pycache/temp置OUT，源仓库/旧脚本/旧账不可写。禁止SSH/联网/RPC/读取.env或key路径/钱包/签名/send/生产启停；不新开任何Codex，不触碰RH。
事实：sender.py SHA b158e9f0e282a3bfd9ecc07b2ed72ebf6b3c1f9cc4bfc8beaca551f61690bef4；新机实际constructor缺crashstate，不能用测试state声称解决。既有readonly<=24 RPC，R5最后209/300余91，本任务真实请求必须0。
只读入口参考 sender.py:_submit_fast、run以及CLI s1_readonly_dry_run=True。上次预算仅refresh_cache模拟5次(2nonce/1balance/1head/1logs)，遗漏full_submit/真实USD/route/GPO/MC3/assets，不能称上界。
目标：
1. 固定源码SHA，追踪从真实CLI只读入口到readonly返回的调用树，列每阶段物理RPC（不是wrapper重复计数）、条件、块tag、是否cache、失败重试/回退。优先_submit_fast及其直接helpers，限读20个文件。
2. 最关键：完整source路径中健康eth_call产生H之后，到ExecutionStateEvidence末闸和readonly返回，尚需哪些物理请求？实际源file:line列表、最小成功分支计数、每1.0s物理间隔下的耗时下界。不能把H距当前头0<N-H<=3/observer真实C阈值改掉。state/header<=6s/HB<=30s不放宽；同块N==H拒。
3. 优先运行一个局部实际source调用probe，所有I/O在最底层mock并记录，virtual时钟只供TEST_FIXTURE；若全_submit不可达，把已达调用和首个未覆分支写清，不绕过安全闸假造full PASS，不把测试observer/crashstate用于生产。必须network/key/sign/send hooks硬拒，记录attempts。成本重活不跑。
4. 从源码给出只读24预算能否成立的条件表达式；动态H跳数/T代币/U持有人按变量列，不凭猜实际生产配置固定值。validate_s1_route_pools一般4*H成功无重试；asset snapshot是去重ERC20代币*去重holder，无额外ETH请求；实际核源码不照抄。
5. 交付TRACE.md(<=60行)、RESULT.json、probe.py/真实stdout/exit(如果probe执行)。必须把static下界、mock计数、真实RPC0、完整上界UNKNOWN明确分开，不能宣称四验PASS。列一个最小下一步建议，不改sender。

反造假三条禁令（原文）：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
所有结论从记录推导。可失败不粉饰；禁止只交计划。
