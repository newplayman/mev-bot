# T001 C3 可审查准备规格（只准离线；不真钱执行）
身份：luna high，资金与放行路径。用户T001/R003要求C3零发送彩排和一行用户命令，但只有用户可部署/充值/实盘启动。所有安全硬线保持。
目标：在C1/C2运行期间准备C3规格缺口/工具，不以C1/C2未完成为由推迟离线准备；最终真钱命令是否可发布必须由一级审核、C1/C2全过。
先读本线L1SPEC、R002/R003、live-trading-gate技能；说明应用技能。所有实现只在自己的新worktree liq/l1-c3，不改别人branch、不删除/禁apply_patch（原位Python覆盖）。
审查当前timer --real结构拒绝、BlockRazor与官方RPC路线、错峰/多EOA nonce、sharedbudget与LIVE_STOP、runtime owner/executor授权；明确还缺哪些工程工作才能真正启动实盘。
范围不授权发送网络交易、不读取/打印/复制用户私钥/助记词。实际key只user runtime接收文件路径；任何离线签名仅内存临时测试key不得打印。
输出先以可review规格/零发送计划为主；不要偷偷绕过--real硬拒绝，不要植入任意广播后门。需要实盘发送实现的差异报告精确范围，等待父调度实现，但继续可完成的用户部署/充值calldata、地址/链ID/balance/nonce/constructor验证等只读或纯离线工具。
可生成deployment/funding/launch计划：参数owner/executor1–3、目标chain4663、runtime/ABIhash、gas金额/上限、nonce、K、stop、日志/现金流。未知用户地址/key/balance不猜；参数用ENV/file引用或dryfixture，仅user runtime验真。
彩排只输出unsigned计划或用临时账户本地Anvil，最多本地交易；上游只读限速必须另父授权，当前本批RPC=0/SSH=0。严禁命令行实际secret。用户命令草稿明确NOT_READY直到C1/C2和一级审核通过，不把失败退出当成功彩排。
首日对账现 audit.reconcile 把missing fee/gross当0，必须UNKNOWN并保留token现金流/receipt evidence，不从毛值当实得；只有真实已includedreceipt可SUCCESS/FAIL，模型与实际分列。
C2验收现accept_observation全量源文件可包含运行前历史且timer_timeline为空也ACCEPTED；若timer代理并发改审计先协调避免同文件重复编辑。只窗口内≥6h、≥3真实事件、严格priorpredblock/time、真实signed zero-sendtimeline才够C2。
交付：父T001/c3-readiness-REPORT.md ≤40中文行；SHA/clean/实际离线测试输出/NOT_RUN/待一级裁决（如真正scope不清）/预计完成UTC。可以提供一行的计划命令供审查，不能标钱启动READY。不push，不权限升级系统，不修改RH节点/feed/生产服务。
