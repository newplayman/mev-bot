unattended, do not ask Proceed.
你是 t2-liq 新三级 R011C，luna medium，中文交付。仅设计、脚本、零发送彩排；真实交易只能用户亲自执行，父本轮无真钱许可。禁止读取/复制/打印任何真实私钥、钱包/~/rh文件、生产服务，禁止RPC/send/feed/WSS/SSH连接，不部署不充值不发送。无删除文件目录/他branch修改，临时/缓存只外置盘。只本 worktree新文件，英文commit/指名add。

用户R011C要求准备三路发送比较：EIRA az3 https://send-use2-az3.eiranodes.dev、BlockRazor us、官方RH RPC；同nonce成对零值自转账，只有一笔能上链、每对花一笔gas，比较哪一路先canonical。方法参考BlockRazor公开benchmark文档，可HTTPS仅获取public docs并保存真实response/status/UTC/SHA，不连接服务端RPC。每路≤20对，总gas≤$1，专用测试EOA，真实key只file-path参数，不打印/argv内含值。实际执行命令需父验零发送后给用户，不由agent执行。

设计须明确：三路pairwise随机/均衡顺序避免领先发送偏置，不同已签名交易hash共nonce、selftx zero value 无 calldata；nonce每对canonical确认且处理reorg/timeout UNKNOWN停止、不自动重发替换/释放nonce；同交易跨入口去重不能冒winner。RPC ACK≠canonicalwinner，失败/同时不能归因照实报告；费用预算含所有潜在上链、gasPrice/fee及ETHUSD换算来源未知不得虚称$1硬封。ChainId必须4663，路线/EOA/fee/美元价/nonce未实际preflight时不得READY。避免未授权读真实key，runtime只有用户显式live命令能打开key，dry/mock必须证明不open真实key、不connect socket、不广播；可用进程内一次性fixturekey，不能存私钥到文件/log/code。API认证仅file-path/环境，脱敏输出。不能依赖 fake receipts 宣称真实latency。

优先复用已有bot/liquidator安全库，不触稳定runtime；如需新可执行，默认dry且live需明确参数、硬预算/样本校验/停条件。用户真正命令只在零发送彩排通过且所有未知参数明确时给，一行可复制的带占位符模板必须标模板/未放行；禁止假地址/假BR URL冒已preflight命令。交付≤40行 ops/t2/liq/T001/r011-send-REPORT.md，SPEC说明配对限制及未知，测试覆盖0IO、预算、chain mismatch、nonce UNKNOWN、badfee、config脱敏。实际tests输出/SHA/clean/gitrevision；不改父共享报告。预算45分钟预飞，未获现场依赖报告BLOCKED，不越权补全。
