[DONE] G006 worker交付；仅只读研究，无签名、发送、状态变更或测试。
工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g006`，分支 `gen/g006-modt-eth`；任务前HEAD `94aaec9db39a18f0b0d3eeff3475a7db931d566e`。
报告：`docs/onchain-research/gen/G006_MODT_ETH_DEVIATION_CN.md`（21行）；结论“伪影”只指0.5%挑战阈值误读，价格偏离真实。
独立读取命令：`python3 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/gen_g006_snapshot.py`；输出同区块26154235及10:24:35Z状态，随后同命令写`snapshot_1028.json`得到区块26154254 / 10:28:23Z；偏离1.542253%、1.542253%、1.559578%，阈值2%、2%、5%，均未challenge且primary选中。
历史命令：`python3 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/gen_g006_historycheck.py`；归档点块26153954（09:28:11Z）、26147054（10-08 10:22:23Z）、26103854（10-02 09:50:11Z）；输出显示一周前偏离约0.64–0.67%、一天前约0.13%、一小时前约1.45–1.59%，均无challenge。
代理代码命令：`python3 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/gen_g006_codecheck.py`；9F983/D08d克隆嵌入implementation `0x9B4655239E91dc9E1f7599bB88FBA41B4542de5B`，ecE51指向未验证implementation `0xcC319eF091BC520cf6835565826212024B2D25EC`。
事件命令：`python3 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/gen_g006_eventcheck.py`；三地址各1条Initialized，Blockscout `next_page_params=null`。
源码对照命令：Python比较 `source_spotcheck_20261009_1000.json` 的 `source_code` 与 `MetaOracleDeviationTimelock.sol`；输出 `is_verified True`、`exact_source_match True`，源码SHA256 `df7900bc6763ef9ed77f62c099fb7dc9429d2ac7c0628791b26418404096d3c6`。
Morpho命令：`python3 tools/onchain_research/gen_g006_morpho_summary.py`；输出快照总借款`24517537.723119892` USD，新增跨HF<1计数/债务`0 / 0`；仅限T10 HF≤1.05且borrowShares≥1过滤快照。
外置原始证据清单：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/gen_g006_manifest.json`，SHA256 `5c3a3f617ced9f3987c1c46955ce1eb14859d8842091cc2fc08d7220b93ed516`。
核心原始SHA256：snapshot `ec6b091c66ba3aface34b418e01a5c29385af32b6db32f50218ca0141a5d458c`；snapshot_1028 `6155a0a5463c0ae751ce95033261d5159095d8203348e884d3fe565115cba6c1`；历史 `50df78706bb54607712727d0210082242f3c9ae8bbe9cbdf675b56e846f77612`；日志 `73e021a2e663c06dfd01c2384339363a76a736072fd7a42d290bbb4e334f3ad6`；Morpho摘要 `99bdcbe7069bc702f56654fef7df914a54317b362dc85b5f3c492091adbf94a4`。
所有Ethereum HTTP请求间隔至少4.2秒；公共RPC仅读；PublicNode 403及dRPC JSON批处理500后改用成功的dRPC单请求/Multicall。无付费key。
代码仅新增 `tools/onchain_research/gen_g006*.py`；未运行正式测试。第三implementation源码、私有准备意图、当前仓位及dust/分页精确总数均UNKNOWN。
