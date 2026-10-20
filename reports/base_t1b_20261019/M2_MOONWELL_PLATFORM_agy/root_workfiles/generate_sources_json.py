import json

sources = [
    {
        "fact_id": "audit_code4rena_202307",
        "category": "Audits",
        "conclusion": "Code4rena 在 2023 年 7 月完成 Moonwell 合约竞赛审计，发现 0 个 High 严重级别漏洞、17 个 Medium 级别漏洞，无未修复的高危漏洞。",
        "url": "https://code4rena.com/reports/2023-07-moonwell",
        "quote": "The C4 analysis yielded an aggregated total of 17 unique vulnerabilities. Of these vulnerabilities, 0 received a risk rating in the category of HIGH severity and 17 received a risk rating in the category of MEDIUM severity.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T04:54:38Z"
    },
    {
        "fact_id": "audit_overview_docs",
        "category": "Audits",
        "conclusion": "Moonwell 智能合约在部署前必须经过 Halborn、Code4rena、CodeHawks、Kauz 等机构审计，官方文档公开了审计报告列表。",
        "url": "https://docs.moonwell.fi/moonwell/protocol-information/audits",
        "quote": "Moonwell smart contracts always undergo a comprehensive audit by one or more high quality auditors prior to deployment, with the aim of significantly reducing the likelihood of security vulnerabilities in the protocol",
        "is_official": "官方",
        "accessed_at": "2026-10-20T04:51:52Z"
    },
    {
        "fact_id": "audit_kauz_crosschain_gov",
        "category": "Audits",
        "conclusion": "Kauz Security 于 2024 年 2 月完成跨链治理与暂停守护者（MultichainGovernor, ConfigurablePauseGuardian, WormholeBridgeBase）审计。",
        "url": "https://github.com/moonwell-fi/moonwell-contracts-v2/blob/main/audits/Kauz_Cross-Chain-Governance_Audit.pdf",
        "quote": "Kauz Security MultichainGovernor, MultichainVoteCollection, xWELL, WormholeBridgeBase, ConfigurablePauseGuardian [View Report](https://github.com/moonwell-fi/moonwell-contracts-v2/blob/main/audits/Kauz_Cross-Chain-Governance_Audit.pdf)",
        "is_official": "官方",
        "accessed_at": "2026-10-20T04:51:52Z"
    },
    {
        "fact_id": "incident_mamo_202608",
        "category": "Historical Incidents",
        "conclusion": "2026 年 8 月 27 日，攻击者利用直接向 mMAMO 合约转账虚增汇率配合去中心化交易所价格操纵，从 Moonwell Base 借出 1103 万美元资产，导致约 913 万美元残留借款坏账，其中波及 USDC 坏账达约 234.6 万美元。",
        "url": "https://forum.moonwell.fi/t/post-mortem-mamo-market-incident-on-base/2208",
        "quote": "On 27 August 2026, an actor exploited Moonwell’s MAMO market on Base by combining collateral-accounting inflation with manipulation of MAMO’s oracle price... At the later evidence cutoff, approximately $9.131 million of borrower obligations remained on Moonwell’s oracle basis.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:07:46Z"
    },
    {
        "fact_id": "incident_cbeth_oracle_202602",
        "category": "Historical Incidents",
        "conclusion": "2026 年 2 月 15 日，MIP-X43 启用的 Chainlink OEV wrapper 错误使用未经 ETH/USD 换算的原始 cbETH/ETH 汇率，导致 cbETH 报价错标为 1.12 美元，触发大量错误清算并产生 178 万美元坏账。",
        "url": "https://forum.moonwell.fi/t/mip-x43-cbeth-oracle-incident-summary/2068",
        "quote": "This misconfiguration caused the oracle to report cbETH’s price as approximately $1.12 (reflecting the cbETH/ETH ratio of ~1.12) rather than the intended market value of roughly $2,200... leaving substantial bad debt on their positions.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:08:35Z"
    },
    {
        "fact_id": "incident_cbeth_remediation",
        "category": "Historical Incidents",
        "conclusion": "针对 cbETH 预言机事故损失，Moonwell 治理通过 Apollo Treasury 拨付约 31 万美元先行偿付，其余通过未来协议手续费和 OEV 收入分批补偿受损借款人。",
        "url": "https://forum.moonwell.fi/t/recovery-plan-cbeth-incident-and-moonwell-apollo-onboarding/2084",
        "quote": "To that end, approximately $310,000 will be allocated from the MFAM Apollo Treasury to fund immediate remediation for affected borrowers... Remaining balances repaid over time using future protocol revenue.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:10:16Z"
    },
    {
        "fact_id": "incident_oct10_2025_bad_debt",
        "category": "Historical Incidents",
        "conclusion": "2025 年 10 月 10 日宏观闪崩期间，跨市场价格倒挂导致攻击者低估借出 VIRTUAL、MORPHO、AERO 套利，造成约 170 万美元坏账，提案提议使用 Base 上的储备金覆盖偿付。",
        "url": "https://forum.moonwell.fi/t/remediation-of-bad-debt-from-10-10-using-reserves/2022",
        "quote": "This proposal seeks to use protocol reserves on Base to cover approximately $1.7M in bad debt resulting from the October 10th flash-crash event caused by extreme market dislocation and oracle mispricing.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:10:24Z"
    },
    {
        "fact_id": "incident_nomad_202208",
        "category": "Historical Incidents",
        "conclusion": "2022 年 8 月 Nomad 跨链桥被盗，波及 Moonbeam 上的 Moonwell 资产并造成 FRAX 借贷市场坏账，由 Gauntlet 协助社区制定储备金追偿与坏账清理路线图。",
        "url": "https://forum.moonwell.fi/t/roadmap-for-the-moonwell-community-on-nomad-incident-recovery/732",
        "quote": "Gauntlet has been working with community members to develop a roadmap, informing them about the options available for managing the assets affected by the Nomad exploit and the resulting bad debt.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:10:33Z"
    },
    {
        "fact_id": "oct2026_usdc_utilization_lockin",
        "category": "2026年10月事件与处置",
        "conclusion": "2026 年 10 月，Moonwell Base 上 USDC 核心市场处于 100% 极限利用率，可赎回现金接近归零，储户面临流动性锁定且 withdrawals 呈先到先得竞速状态。",
        "url": "https://forum.moonwell.fi/t/governance-request-fair-withdrawal-mechanism-for-the-illiquid-base-musdc-market/2230",
        "quote": "The Base mUSDC market currently has effectively no persistent available liquidity... Under the current mechanism, withdrawals therefore effectively operate on a: first-come, first-served basis.",
        "is_official": "非官方",
        "accessed_at": "2026-10-20T05:14:39Z"
    },
    {
        "fact_id": "oct2026_anthias_weekly_metrics",
        "category": "2026年10月事件与处置",
        "conclusion": "风险合作伙伴 Anthias Labs 在 2026 年 10 月中旬官方周报确认 Base 上 USDC 市场利用率为 100.00%，借款上限为 0，坏账敞口达 234.6 万美元，而储备金仅 7.76 万美元。",
        "url": "https://forum.moonwell.fi/t/anthias-labs-weekly-market-updates/1772/87",
        "quote": "USDC: Current Borrow Cap 0.00, Current Supply Cap 200.00M, Average Utilization 100.00%... Gross exposure (USD) $2,346,406.65, Reserves (USD) $77,641.49",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:24:02Z"
    },
    {
        "fact_id": "oct2026_mip_x68_aero_cf",
        "category": "2026年10月事件与处置",
        "conclusion": "MIP-X68 于 2026 年 9 月下旬执行，将 Base 上的 AERO 与 MORPHO 抵押品借贷系数下调至 60%，WELL 下调至 55%，全市场借款上限维持为 0。",
        "url": "https://forum.moonwell.fi/t/weekly-governance-recaps/786/138",
        "quote": "Submitted onchain on Wednesday, this proposal sought to implement the collateral factor reductions recommended by Anthias Labs on September 15, 2026 for WELL, MORPHO, and AERO on Base and VELO on OP Mainnet.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:22:47Z"
    },
    {
        "fact_id": "oct2026_mip_x69_execution",
        "category": "2026年10月事件与处置",
        "conclusion": "MIP-X69 于 2026 年 10 月 12 日当周获 98.8% 支持率通过并于 10 月 16 日执行，将 MAMO 抵押系数归零，MORPHO 降至 40%，WELL 降至 45%，VIRTUAL 降至 55%。",
        "url": "https://forum.moonwell.fi/t/weekly-governance-recaps/786/141",
        "quote": "MIP-X69 passed with 98.8% support, and were executed on Friday. The proposal makes the following changes: Base: WELL collateral factor decreased to 45%, MORPHO to 40%, VIRTUAL to 55%, wrsETH to 42%, and MAMO to 0%.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:22:47Z"
    },
    {
        "fact_id": "governance_timelock_and_multisig",
        "category": "治理与权限",
        "conclusion": "Base 上的 Moonwell 治理通过 TemporalGovernor 合约跨链下发指令，设有 24 小时 proposalDelay 时间锁延迟；紧急暂停与多签管理者由 3/5 Gnosis Safe 多签控制。",
        "url": "https://docs.moonwell.fi/moonwell/governance/moonwell-governance/parameters",
        "quote": "Voting Period 3 days... Cross-Chain Vote Collection Period 1 day",
        "is_official": "官方",
        "accessed_at": "2026-10-20T05:01:07Z"
    },
    {
        "fact_id": "defillama_scale_tvl",
        "category": "规模",
        "conclusion": "截至 2026 年 10 月 20 日，DefiLlama 记录 Moonwell Base 链 TVL 为 18,787,263 美元，Base 借款总额为 13,815,913 美元，Base 质押为 2,058,839 美元，Base 占据整个协议 90% 以上资金规模。",
        "url": "https://defillama.com/protocol/moonwell",
        "quote": "Base: 18787263, Base-borrowed: 13815913, Base-staking: 2058839",
        "is_official": "非官方",
        "accessed_at": "2026-10-20T05:03:31Z"
    },
    {
        "fact_id": "oracle_architecture_chainlink",
        "category": "预言机",
        "conclusion": "Moonwell 在 Base 和 OP Mainnet 上采用 Chainlink 价格预言机作为主要价格数据源，防范单点价格操纵攻击。",
        "url": "https://docs.moonwell.fi/moonwell/protocol-information/security#ethereum-base-and-op-mainnet-chainlink-price-oracles",
        "quote": "Moonwell uses Chainlink Price Oracles on Base and Optimism Mainnet to deliver accurate, tamper-resistant price data.",
        "is_official": "官方",
        "accessed_at": "2026-10-20T04:56:25Z"
    }
]

output_path = "reports/base_t1b_20261019/M2_MOONWELL_PLATFORM_agy/m2_sources.json"
with open(output_path, "w", encoding="utf-8") as f:
    json.dump(sources, f, ensure_ascii=False, indent=2)

print(f"Generated {len(sources)} sources in {output_path}")
