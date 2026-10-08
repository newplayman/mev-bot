# T008p 末态价格优势池的方向留存（主验）

冻结3117记录、按同序token对与排序pool pair定义A/B，用exact Fraction计算双向price ratio×AMMfee。A_HIGHER/B_HIGHER只是价格优势池标签，不是实际买卖腿、资金流或交易执行方向。

655个前后末态纯AMM spot均正记录中，612同价格优势池、43反转（A→B24、B→A19），6.564885%。不能将对称max边际均正等同同方向价差残留；未认证对手触发、过冲成因或全区间价格。

去重3083路线/末态样本块（997unknown/684正/1402非正），实际statefingerprint冲突0。相邻正采样且中间无已观察非正/unknown的对：gap1共9，8同优势池/1反转；gap>1共322，218同/104反转。样本差异不能作因果证明，缺测区间始终UNKNOWN。

低观察from≤1/2/5且≥2正采样的路线0/11/33；≤2为6全部正采样同优势池、5有反转；≤5为17同、16有反转。历史n<5为0/11/22。两个非空低from队列均没有gap1正采样邻对。空队列金额未知，不能因空计为真实0。脚本浮点associatedcash不作为本次账目证据；以此前I的Decimal报告为限。

主9pytest/.24s、独立matrix/每档计数对账，证据primary_independent_direction.json。连续性字段以及脚本assembled_verdict不采：相邻块末态仍不足证明块内持续、有限amount执行或净利润。DONE只覆盖冻结输入几何计数，通用未来认证不在范围。无RPC/部署/实盘，未来净USDh UNKNOWN。
