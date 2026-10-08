# T008l 额外乘性损耗几何预算（主验）

3117选择末态：698纯AMM spot正、1419非正、1000未知。对正态M=max(price ratio)*AMMfee，额外损耗打平阈值L=1−1/M。主exact Fraction独算698个L全部相同。半开分箱<1/1–5/5–10/10–25/25–50/50–100/≥100bps为434/156/33/36/28/7/4；末档n4退化。只是无限小乘性成本反事实，未测tickdepth/有限amount/netUSD。

**税缓存统计不采**：主代理唯一retry spec混淆raw probe缓存status=OK与订单tax_status=KNOWN。9c tools/shadow/quote.py lookup_cached_tax_status通过get_cached_tax_result读取腿deficit，再产生订单KNOWN；rh_plan/src/tax.rs仅消费订单KNOWN，而非raw条目。worker修正版强制raw条目KNOWN导致2117全部UNKNOWN，不能据此说所有池税cache不可用。保留初版和修正版作审计，不再延原40min预算修复。后续消费此工具必须先修状态层映射；当前不得用于研究可达性裁决。

工厂metadata不能认证source身份；quote-config判断Base仅研究选择，非历史实际执行Base。静态Oct7cache并非历史同期，不解释残余原因。10主tests通过仍不能替代上述源码差异主验。仅几何数值被采；缓存任务BLOCKED，未来剩余USDh UNKNOWN。无RPC/部署/实盘。
