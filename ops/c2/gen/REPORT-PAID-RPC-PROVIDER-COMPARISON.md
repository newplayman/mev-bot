[ESCALATE] dRPC vsAlchemy官方对照正式落盘重交；按一级01:48Z新令离线默认dRPC，local日1.9M CU/$0.57、月$17，用户开户+控制台证据前不接入。

实际UTC 2026-10-14T01:52:25.604784+00:00。补正：首费用脚本用Decimal字符串尾零等号导致assert中断，第一次T069通知早于文件落盘已单独撤回；本次用数值Decimal断言，报告/证据存在核后才重新通知。数值$17.6904不变，无费用/账户操作。只官方网页读与本地算式，不新chainRPC/读key/改生产。

| 项目 | dRPC付费 | Alchemy PAYG |
| --- | --- | --- |
| 官方单价 | $0.30/百万CU，普通RPC20CU：[价格](https://drpc.org/docs/pricing/compute-units) | $0.525/百万CU，按方法：[价格](https://www.alchemy.com/pricing)、[PAYG](https://www.alchemy.com/docs/reference/pay-as-you-go-pricing-faq) |
| observer方法费用 | call/logs普通20CU | call26/logs60/head10/单笔及整块receipt20CU；整块receipt吞吐500CU不同于收费20：[方法表](https://www.alchemy.com/docs/reference/compute-unit-costs) |
| 0.5–1rps仅eth_call/30天 | $7.776–15.552 | $17.6904–35.3808；不享Free30M抵扣：[账期说明](https://support.alchemy.com/articles/2763974712-why-did-my-invoice-suddenly-increase-on-pay-as-you-go) |
| 提供商硬闸 | 文档有key CU/日与每分钟IP CU限制，月美元hardstop未证：[key配置](https://blog.drpc.org/drpc-key-settings-fine-tuning-for-top-performance/) | 文档支持USD/CU Usage Limit到限停止，账户实设未证：[限额](https://www.alchemy.com/docs/how-to-set-usage-limits-and-alerts-for-your-account) |
| 告警 | 余额美元warning/critical，不等月支出cap：[余额告警](https://blog.drpc.org/rpc-balance-notifications-in-usd-stay-informed-and-in-control/) | usage alerts；要求用户证18cap/10+15告警及账户/账期绑定 |
| Base方法 | [Base专页](https://drpc.org/docs/base-api)有call/logs/head/txreceipt，getLogs标paid-only；整块receipt专页未列，UNKNOWN，不能拿其它链导航作Base证明 | [Base清单](https://www.alchemy.com/docs/base/base-api-overview)五种读方法均列；新账户端点实测仍待授权 |
| 当前选择/准入 | 一级推荐/实现默认；用户console日1.9M CU/充值<=17+关自动续充(若预充值)+独立key证明尚未交，不接 | 备选；用户开户/18USD硬cap证明尚未交，不接 |

Alchemy只.5rps eth_call已$17.6904，18余$0.3096；head .25rps再$3.402会超20。全部固定.5call+.5logs按现60CU=$58.5144/月；CU解释页旧示例75则$68.7204，预算保差异不选便宜旧价替代。官方PAYG全usage收费不扣Free30M。[当前CU成本](https://www.alchemy.com/docs/reference/compute-unit-costs)、[CU旧示例](https://www.alchemy.com/docs/reference/compute-units)、[PAYG账期](https://support.alchemy.com/articles/2763974712-why-did-my-invoice-suddenly-increase-on-pay-as-you-go)
依最新INBOX01:48Z：default dRPC且enabled=false；本地日1.9M CU和$0.57双核、月$17（更严格于旧18），先于keyread/paid dispatch/供应商闸；普通20CU按日cap可支持平均1.099537rps。30d日额17.1、31d17.67都可能超过local月17，月闸须提前停，不能自动切月重置/越过旧账或把31d硬称17.1。dailyCU重置时区与账期边界须用户console证，复用旧key2拒。
本地账每付费attempt前预留最坏CU费用，failed/重试保留费，逻辑去重仅阻重复dispatch/复用真实缓存；同逻辑两次真实HTTP需计两笔，不能按logical_id少记费用。observer eth_call优先付费；head/getLogs/S0免费并计交通账，sharedban600/禁ban端点重试、免费额度UNKNOWN不擅抬闸，S1R5冻结规则不动。
1.00rps是现observer每块固定log+call的必要下界，不含head/receipt/S0也非单paidcall需求；30min恢复模型3.424仍未成为配额批准。若全RPC硬限1rps常开不能保证跟头，设计付费调用.5rps骨架与免费其它方法分路，新增paid线路速率变更/生产部署仍单独审核。
控制台证据必须绑定新账户/key引用/日CU cap和余额alerts/无自动续充(若预充值)/Base8453方法/官方CU价格；文档存在不等账户已设。月USDcapUNKNOWN可按用户新批准的日CU供应商硬闸+本地月17组合，不再套原“供应商月USD18”唯一条件；缺任一当前配置证明仍BLOCKED，不开账户不联系provider。
资料/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/provider-paid-comparison-f1928b17632a42c4ba48750853f429f3/official-facts.json、independent-cost-models.json已存在，Decimal数值断言真实过。已独立append最新修订到在跑SPEC与DATA state（未宣worker已读取），paid medium61682/guard61675默认档；S0 high63315/guard63311第二质量轮02:10Z继续。官方对照已完整，等待当前两工程交付即验，下一T070。
