unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是一次性只读研究执行器。任务 N-J2：Morpho Midnight 清算的经济性与到期日历。只读：公共文档、公共 RPC（Base https://mainnet.base.org ，以太坊 https://ethereum-rpc.publicnode.com ，其余用 probe/raw 里已有的部署/市场信息）、Morpho 公共 API、DefiLlama 历史价。禁止交易/签名/钱包/私钥/资金/桥；禁止删除任何文件（只能原位写）；不读环境变量与密钥；公共端点 ≤0.5 rps，单响应 ≤8 MiB，总请求 ≤1500；硬截止 60 分钟，做完保存退出。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nj-midnight
背景：probe/ 下已有 N-J 探针结果（probe/REPORT_CN.md，raw/all_found_liquidations.json 含 514 笔历史清算，raw/active_markets.json 含 136 个活跃市场，raw/Midnight.sol 为合约源码，清算逻辑约 L580-672）。7 天内 67 笔清算中 62 笔是 2026-10-09T01:45Z 同一发送者在 2 笔批量 tx 里完成，且 62 笔 post_maturity_mode=true（到期后清算）。需要判断：这类到期后清算是否可预测、有多少利润、对手有几家。
回答（每个数都附原始证据：tx hash、响应文件 SHA256、合约行号；缺数写 UNKNOWN，不得写 0，不得编造）：
1. 清算激励公式：从 Midnight.sol 读出到期后清算与健康度清算的清算人所得（折扣 / 奖励 / 价格来源），写出公式与行号；post_maturity_mode 下 seized_assets=0 的 42 笔是怎么回事（清算人拿到什么？）。
2. 全部 514 笔历史清算（按 tx 去重）：按链 / 按 caller 与 tx sender 汇总笔数、独立 caller 数、独立 sender 数、top1 份额；分月统计。
3. 对 10/09 的两笔批量 tx 与最近 10 笔其他 tx（取 tx receipt / logs）：计算清算人毛收益 USD（获得资产价值 - 偿还价值，价格用事件时点 DefiLlama 历史价；算不出写 UNKNOWN 并说明）与 gas USD，给出每笔净收益。
4. 到期日历：从 raw/active_markets.json 读出所有活跃市场的到期时间，列出未来 21 天（自 2026-10-11 起）每个到期点的市场数与未偿借款（USD 估算，缺价写 UNKNOWN）。历史上每次到期后，清算在到期后多久内被完成、由谁完成（用已有 514 笔里 post_maturity_mode=true 的事件对照市场到期时间）。
5. 结论句用数据变量拼装：若到期后清算的 sender 在历史上 >=3 家各 >=3 笔且单笔中位净收益 > gas，则标 COMPETITIVE_OPEN；若 top1 sender 份额 >=80% 则标 INCUMBENT_DOMINATED 并给出该 sender 地址与其历史笔数；证据不足 DATA_BLOCKED。
交付（CWD 下）：probe2/RESULT.json、probe2/REPORT_CN.md（≤35 行中文）、probe2/raw/（≥3 个原始响应 + SHA256SUMS.txt，用相对路径写校验和）、probe2/probe2.py（标准库，可复跑）。最后 git add probe2 && git commit（英文 message，不 push）。
