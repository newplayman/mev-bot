[DONE] N016 成交量筛选已交；三链经济闭环已排队实启脚本（T074）

最新N016取代长尾扩张：低于日均5M不再派，Qtum/Archway只做完当前轮，不返修/重派。
实际读取DefiLlama overview/dexs原始响应，SHA d3325fb11c503c26597d807c0052851b70401addcb7a1993f9a2a6a31e4397ce。
另7链overview子接口均HTTP200且SHA复核；真实回执UTC/URL/bytes存外置nevm/n016/ranking。
30日均=total30d/30：NEAR192354688.13、Tron63856419.97、Injective12096822.31 USD/day。
HyperCore Spot Orderbook日均148410410.27，但缓存仅native盘口快照/HyperEVM receipt，不具native成交账本。
不把Hyperliquid L1混合EVM总量316981790.95或Interface重复量冒充HyperCore；因此native raw优先三条选NEAR/Tron/Injective。
Aptos6112288.53排后；TON4742668.57/Osmosis962787.17低于门槛，不重派。
overview逐协议分链加总与全局量不一致，未把加总当精确排名；首批链用chain API交叉核验。
排序N016_CHAIN_RANK_CN.md 17行，限定N015首批候选；不假称已验证所有未知链架构。
经济任务单个新执行器45min覆盖三链，共享实际闭环函数+各链raw adapter，不重开HTTP/RPC。
要求owner/gross/中间资产dust/实际DEX成交、费用tip和同owner失败费；原生单位向量、同窗DEX价USD、可达与设施成本。
明确UNKNOWN与0、合成与raw、完整净额与partial_known_net边界；禁止稳定币1USD/路由利润归signer/费用双扣。
新worktree wt-nevm-n016-economic，分支nevm/n016-economic；三级仅自有N016命名路径。
当前Qtum/Archway两luna仍在跑，按一级“已派跑完”保留，不能立即开第三个。
实际排队scheduler93522+watcher93523，脚本30秒检查空位（非模型轮询），一空即派三链经济任务。
STARTED尚不存在，未声称模型已派；实际模型/PID/45min绝对截止将写STARTED并自动notify。
若整点agy恢复，新任务自动flash-medium；未恢复直接luna medium，任意codex额度错停止新派并ESCALATE。
排队最长70min，无空位则交BLOCKED；只读硬线/不付费/不动钱包不变。
TASKS/状态板/N003已记，notify后结束本轮；完成由watcher自动唤醒验收。
