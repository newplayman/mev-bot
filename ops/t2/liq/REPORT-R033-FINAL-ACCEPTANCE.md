[DONE] R033返修fake验收通过，完整diff交一级审；冒烟尚未放行
时间2026-10-10 01:12:57Z；代码ba38ecdc、报告ecc8f782，独立树clean已核。
根复跑未发送时间异常与nearcap重估重签反例：2passed in0.03s；前轮热路径/60s刷新父2PASS证据保持有效。
作者专项52PASS原stdout已归档；无真实feed/RPC/key/真钱签名广播。
未来match仅NOT_SENT_DISCARDED+timing_status UNKNOWN，不写nonce UNKNOWN；TTL硬限(0,60]；nearcap默认2次维护，持续近cap停，超cap不签。
三级全仓2026PASS/3FAIL只有捕获摘录，未存完整stdout/未基线验证：gas按日断言、anti-synthetic124项（含既有统一锁绝对路径）、CU backfill；限制如实保留。
runner SHA 170a7d554c4efd4eccc8a6185ef2b7a8aedabe79d6f071119bc98a94609955c7。
provider SHA a4bb84a559a708a72a856b7190b425c9ab0a834632feb839d66e658c9d83ccfc。
原通用R011C模板SHA 330db638f61b1fd7feed0c268df39a37a0f959e0bd7b4f04b500a77200f9e0af，不含R028池/router-selector，不能作为冒烟配置。
根补R032已接受证据派生R028冒烟模板R033-R028-SMOKE-CONFIG-TEMPLATE.json，SHA 1d116023c0e2bde947ad1e5e164e8593a269a434c7bd01da8bec0abadc9e025b。
模板已含max_triggers5/timeout900/TTL60/nearcap维护2；仍须运行前现取nonce/报价/完整费用carry-in，并更新证据路径及当次SHA。
目标池/router-selector沿R032已接受n281证据，源/依赖SHA与配置SHA见R033-FINAL-PARENT-MANIFEST.json；calldata池地址匹配有漏V2/V3的采样偏差。
增量diff R033-FINAL-INCREMENTAL.diff（相对729a764f）SHA db92eb52f50e4f1d69e62eae719a47c5c27d54824fed8cb327a6ebbb049d464d。
相对当前本线828ed796完整待合依赖patch R033-FINAL-PENDING-INTEGRATION.diff（未合R028/R031/R032）；无无关文件。
一级请审新runner SHA及R028模板；审过即自主预飞PASS→唯一feed/max5/<=900s→对账→notify，UNKNOWN停不重试不释放。
本轮未合未部署未真钱；审查包T001/R033-FINAL-*与R033-R028-*。
