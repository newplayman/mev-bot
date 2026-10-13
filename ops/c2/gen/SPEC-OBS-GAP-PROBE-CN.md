unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium，单问题OBS-GAP-PROBE：完成一级05:55Z明确预授权的缺口免费归档可行性小测（总<=20次调用，不阻塞部署），不是生产补数、不是S1的额外预飞。独立worktree只读，所有脚本/raw/report放外置DATA，不改任何repo文件/进程/生产/账本/游标/gaps。30min截止。
先只读ops/c2/gen/REPORT-OBS-DEPLOY.md、tools/onchain_research/gen_c112_base_shadow.py中的MORPHO_BLUE/TOPIC_LIQUIDATE/SEL_MARKET常量与指定注册表一条真实market，不通读仓库；禁止派下级。原缺口[52526121,52543427]17307块UNBACKFILLED_GAP，新机438283仍旧/生产U26D599177未动。
只用免费https://base-rpc.publicnode.com与https://base.drpc.org，从Mac执行只读JSON-RPC，串行全任务>=1.05s/请求（<=1rps），不调用key2/Alchemy/付费/代理/换IP。所有发出HTTP尝试含失败/重试先记append-onlyledger占20总额度，超过立即停止；没有预算重置/进程重启另开20。此20是OBS归档小测一级独立授权，与已超额的S1预算分开记账，不调用S1钱包/nonce/config/key/交易演练。
测量建议控制在20内：先读Base chainId/head及其UTC（2-3次），随后两端点对固定历史块gap_start/mid/end每个窗口1块或<=5块eth_getLogs（Morpho地址/topic，不扫全部），选1个已有事件块做publicnode eth_getBlockReceipts固定块和drpc单笔receipt交叉核；同块hash/gas/egp/l1Fee/topic一致性。若窗口无事件可再探少量相邻块但仍20封顶；无事件不能外推整个gap0清算。
用指定30registry真实market_id对一处gap内固定块eth_call Morpho.market(bytes32)（SEL_MARKET+id）验证历史状态，不查钱包；返回成功仅说明该方法该深度小窗口可用，不宣称全17307块已补齐。精确分开eth_getLogs/receipt/BlockReceipts/历史eth_call支持与403/429/超时，记录HTTP状态+原始body、alias、block、UTC、请求序号/数、耗时，未知阈值UNKNOWN。
若drpc支持历史日志与receipt但publicnode封档，可给免费后续补数分片计划/预计请求数量和可能时长（范围估算附假设，不实际开全量），不修改UNBACKFILLED_GAP账目、不启动observer、不改生产任何文件。不能移除gap或把探索成功当完整回填。
DATA/REPORT-OBS-GAP-PROBE.md<=30行首行[DONE]/[BLOCKED]，给逐case实际结果/总请求/空窗口影响/方法局限/原始证据路径及SHA，原始日志所有attempts都可复核。不gitcommit，二级验收/报告。TMPDIR外置，Mac进程<300MB，避免大量安装/构建。
硬线：不真实交易/签名/广播/资金/钱包key/桥/任何生产重启或配置/删除resetforcepush/节点18.191.158.48或~/rh/路由器；不SSH任何机器，不碰S0/S1及U26D599177/新机438283，所有网络仅上述免费Base RPC的只读小测。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-gap-probe-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-gap-probe-20261013
FIXED_REGISTRY: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json
