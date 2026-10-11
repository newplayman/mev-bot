unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是一次性只读研究执行器。任务 NCV：Base 普查窗口的 top-20 交易手验。只读：Base 公共 RPC（https://mainnet.base.org 与 nc_rpc_pools.json 里的 base_pocket 端点，二者合计 ≤1 rps、单线程）、DefiLlama coins 历史价。禁止交易/签名/钱包/私钥/资金/桥；禁止删除任何文件（只能原位写新文件）；不读环境变量与密钥；总请求 ≤1500，遇连续 3 次 429/4xx 即停并写 PARTIAL；进程 RSS <300 MB，命令前加 nice -n 10。硬截止 100 分钟，保存断点。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nc-verify
数据（只读，已回存到 Mac）：根目录 R=/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/t106_final_20261011T2200Z 。窗口目录：$R/main/base_20261010_00，$R/ba/base_20261010_04，$R/ba/base_20261010_08（每个含 result.json、cyclic_txs.json）。cyclic_txs.json 是列表，字段：tx,block,from,to,path_len,pools,types,pos(净流入 token→raw 数量),extra_pos,gas_usd,gross_usd,net_usd,suspect(bool),dust(bool)。RPC 池配置：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/tools/onchain_research/nc_rpc_pools.json 。若 $R/ba 下后续出现 base_20261010_12/16/20，同法补做（脚本须接受窗口目录参数）。
背景：普查工具按"swap 事件净流入×DefiLlama 价"估值，易被薄流动性/错价代币放大（suspect=true 已被排除出 headline）。判据需要 top-20 手验：确认这些"套利"在链上真的是闭环净盈利，而不是错价、转账/空投、清算、rebase 或单边倾销。
任务（每个窗口）：
1. 从 cyclic_txs.json 取 suspect=false 且 dust=false 的 gross_usd 前 20 笔（另列 suspect=true 的前 5 笔，只做分类不计入）。
2. 对每笔取 eth_getTransactionReceipt（含 l1Fee/gas 字段），解析 ERC20 Transfer 与 WETH Deposit/Withdrawal，计算 from EOA 与 to 合约（及 tx 内起止 token）的各 token 净变化；核对：(a) 起始 token 与结束 token 是否同一 token（闭环）；(b) 净变化折成 USD（用 DefiLlama 在该块时间附近的价，且 token 须有 confidence≥0.9，否则标 ILLIQUID_PRICE）；(c) 净盈利是否 > 该笔 gas+l1Fee；(d) 是否含失败/回滚特征或明显转账/空投/清算（标 NON_ARB）。
3. 对每笔输出分类：GENUINE_ARB（闭环、稳定币或 WETH 计价净盈利、价格可靠）/ MISPRICED_ILLIQUID / NON_ARB / UNKNOWN，并给复算净利 USD 与工具原值的差。
4. 汇总每窗口：20 笔里 GENUINE_ARB 的数量与复算净利合计、与 result.json 的 headline 净利对比；把 GENUINE_ARB 复算净利按 bot（to 合约）聚合，给 top1 / top3 份额。
5. 全部结论句由变量拼装，缺数写 UNKNOWN，不得凭空推断。
交付（CWD 下）：ncv/RESULT.json、ncv/REPORT_CN.md（≤30 行中文，关键数括号注证据文件）、ncv/tables/top20_<window>.csv、ncv/raw/（新抓取的原始响应 + SHA256SUMS.txt，相对路径）、ncv/ncv.py（标准库，可复跑，支持断点）。最后 git add ncv && git commit（英文 message，不 push）。
