[DONE] observer共享暂停21行10min条件在已采样范围验过；真实lag2250仍明显积压，继续30min，不视为跟链头/性能PASS。

实际UTC 2026-10-14T00:58:26.789162+00:00。3593900/4fb7存活、保护S03539915/908277与三source/R5 manifest断言真；10min检查elapsed604.014959s，cursor52572614→52572778=164块（非HTTP数），gaps1/SHA8dc6dd11完整不变。唯一链头请求选择未暂停publicnode，独立head52575028/保守lag2250，0probe_error；未动S0/S1/U26D。
出现真实drpc共享暂停至01:05:07.237076；00:55:12→00:55:44→00:56:17→00:56:42三个完整暂停区间，两套native last_dispatch与observer endpoint attempt增量均0。关键对比原c32在ban内50s还drpc+32，新版已守已发生共享ban。监视从部署后约8min才完整每30s采样，前段只有启动/00:53只读点，不宣完整10min全时刻零违例；暂停线上有效覆盖90.294s。
10min条件原文只有推进/不加gap/paused0dispatch/取真实head，无<150阈值，不因旧00:03单行提速门槛擅回滚。HB仍00:46:40/内部lag1256旧值，必须使用本次独立lag2250。大eth_call/自有429共享600写入与性能残余留RPC-SPLIT，不宣已根治。
本次持续守护34751/同步30591继续至01:16:40再取至多1head核。条件实失败自动回c32+更新主源/同步/ESCALATE；不重复head/RPC探针。原证/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pause-deploy-7eeaad4be44c44ff84528d70adf38ce9/condition-10min.json、samples.jsonl、independent-10min-audit.json；根逐项反算progress/head/gap/paused dispatch全过，原产物保留。下一T061验S0活性high21324，两质量轮后部分收口；RPC-SPLIT high35910在跑。
