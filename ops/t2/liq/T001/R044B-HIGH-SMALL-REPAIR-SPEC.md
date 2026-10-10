unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
原执行器同session gpt-6-luna high一次小返修；沿用原绝对截止2026-10-10T16:54:52.981893+00:00，不升级不增预算。原16:13Z spec安全硬线/反造假条款不变；禁止钱包/私钥/真钱/feed/RPC实采/删除，tmp只外置盘，禁止/tmp重定向。只修改本wt-liq-r044-analysis-b-high。不要做大改，不等A，只交下列小修和实际测试证据然后退出。
1. 阻断native单位：calculate_receipt_net_flow的native_trace_delta已由调用方和schema标native_trace_delta_wei，却直接total += native*USD。必须除1e18再折价；gas仍wei/1e18，避免native已含gas又扣一次，明确此字段是pre-gas tx内部native transfer净变化。缺证/单位未明确标UNKNOWN。根用现有receipt fixture+native=1000000000000000000、nativePrice=2000、tokenNet=1.99、gas=21000*1gwei、L1fee0得actual 2e21，期望2001.948。加+1/-1 native单位回归和缺native UNKNOWN，必须走extractor或CLI E2E验证字段路由，不能只有helper自测。
2. 小边界修复：N+1下界≤0但上界>0只能UNKNOWN/区间可达性未证，不能MODEL_UNVIABLE（仅上界≤0才证不可行）。lower=0 upper=1回归，正/负和NaN非有限数不得KNOWN/REACHABLE，错误idx数量格式给UNKNOWN不要抛崩。只必要几行和反例。
3. 更新READY.json/REPORT/RUN_PLAN元数据为当前branch、本档base/commit、真实生成UTC与实测测试数；旧15:49/19tests/63e95964/旧deadline不得当本次交付证明。原文件原位更新不delete-add。READY明确最小包能运行、数据PENDING，native/price/trace/state没证UNKNOWN允许。
4. RUN_PLAN废弃旧9679 census/旧B-luna路径。A实际PASS可能缩表540/135，不能死锁要求1080；将expected-watchlist-count作为冻结实际A输入的可配置参数（原1080只是未缩原值），SHA/metadata/side-index契约保留。不要改A树，本档只解释如何按实际PASS freeze传入计数，不扩免费RPC。
完成给实际SHA/gitstatus/≤25行报告，原21tests和上述必要回归实际输出。原8新schemas仍需存在；其他未证实现写UNKNOWN，禁止大范围继续研究和自跑长采集。
