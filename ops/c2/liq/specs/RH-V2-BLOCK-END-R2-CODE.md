你是 c2-liq 三级 codex gpt-6-luna high，资金路径编码例外。一级2026-10-13T16:36Z最新R2：只写代码/测试/离线dry-run，不签名不发送不启动实盘。独立worktree基线f2bee33a，V2两腿，不部署V3，不扩池名单/新hook，不复活C036/C039。
本单≤25min集中实现/验证现有引擎最小闭环；长编译可AMD后台但必须给PID/资源/日志守护，不让模型陪跑。禁止代码agent在节点18.191.158.48/18.224.1.114、禁止节点~/rh/生产起停/秘密/实盘ARMed/移除STOP/删除/改AGENTS。
目标：真实引擎已有V2两腿路径中完成R2必备②④⑤，与官方信号及独立台账契约对接。先精准读 rh_engine/src/runner.rs args、block-final调用、rh_replay config/pipeline块末入口、rh_plan/src/{math,plan}.rs、rh_ctl风控与现有tests，不通读仓库。若已有功能给证据复用，不能只写与引擎不接的helper假称就绪。
1 信号只能官方feed；报价源参数可node_local/remote切换，私有RPC来自配置安全引用，source+target block/hash必须记录。只用已完成BLOCK_END状态，显式eth_call blockTag/hash或现有block-final结算证据，禁pending/块内中间状态；错块/未final/陈旧/未知fail-closed SKIP。保留已有 --quote-mode block-final并令R2候选强制；不要修改生产feedguard/开启新连接。
2 minProfit借款币tokenQuote原子单位，decimals与事件价格有来源，ceil(3×预期gasUSD/借款币USD×10^decimals)，现有利润下限取更保守max；未知或非有限/无价/负值拒，证明最终ABI minProfit实际使用。零本金Morpho flashloan，不新加库存200/单笔100/名义上限；旧硬编码nominal limits如阻挡须报告、候选仅在授权未开前可修相关必要配置但不扩大token/pool ACL。最坏只有gas；不得伪造flashloan实证。
3 风控候选 LIVE默认off，停机文件每机会/签发前核，gas日预算参数由用户定（未定=>无法live），累计已付+UNKNOWN保留+本笔最坏gas；50次滑窗revert率>70%停（注明样本窗口分母），重启不能reset绕过，receiptUNKNOWN即停。单feed连接/主机guard沿用不绕过；不创建daemon、不移除任何STOP、只加离线fixture STOP与测试。
4 每机会日志明确signal_source=official、quote_source、quote_block/hash、block_end、detect_slack、decision/skip_reason/sendns/receipt block/index；逐小时AB source选择只实现确定性UTC选臂/显式覆盖，并关联同机会双源报价偏差（做不到在线切换可纯离线配对但说清边界）。不把node feed latency当报价增益。
5 Rust回归：相关已有unit/integration tests + 新midblock拒/错块拒/未知价拒/minProfit 6和18decimals且>=3gas/浮点ceil边界/STOP/revert71%vs70%/gas未知/defaultliveoff/AB小时边界。在AMD自有stage用nice10/jobs2/进程≤4GiB，总≤8GiB；复用 /home/d3/mev-research/liq/rh-proof48h-offline-20261014/target 缓存但用独立stage或CARGO_TARGET_DIR避免并发污染。Mac不cargo编译；禁止live/sign/sendRaw/feed/节点RPC调用；新机dry-run由t2窗口后续只读执行，本三级不SSH新机。
交付 REPORT-RH-V2-BLOCK-END-R2.md ≤40行（中文），实际源码SHA/gitcommit/原测试退出码/二进制features与sha/接口命令说明为纯offline/shadow（不能可直接误启动live），改动如何到真实引擎/ABI的file:line；生产binary未部署与新机dry-run/链上flashloan仍UNKNOWN。对原始现有问题不claimPASS。只提交本单明确文件，不add-A、不改别人分支。完成通知c2后退出。

## 追加一级用户决定 2026-10-13T16:47Z（优先于“gas预算待用户定”）
真实V2套利：gas 日≤3 USD、48h累计≤6 USD，写入候选风险配置并机械校验；LIVE默认关闭，不签发。UTC日与固定48h起点明确，跨日/重启不重置累计；已付+UNKNOWN保留+本笔最坏gas计预算，未知金额/缺价格fail-closed，测试3/6边界、跨UTC日、重启、UNKNOWN保留。日限制不能当单笔名义上限。
节点裁决只按R2两项证据：真实V2成交+捕获率r（分母是可执行机会，缺失/未知单列）及本地块末报价vs远程逐小时AB。节点臂无优势则关；有优势且r×两腿可执行日额≥25.2USD留；有优势有成交样本不足由用户选择延期72h同信封或先关；0成交但引擎正常、工具未备好按规则关。二级不得自行停节点/延期。
V3只离线compile+fork验收不部署；五项03:30Z汇总，一级再拟探针/V2两份授权。候选可默认LIVEoff而可授权启用，不要以永久拒绝live的影子helper冒充真实引擎准备就绪；未能接线如实UNKNOWN。
