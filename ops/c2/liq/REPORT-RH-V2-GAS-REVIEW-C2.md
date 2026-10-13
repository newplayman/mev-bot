[ESCALATE] d7805029日3/48h6预算未通过二级终验：Unix分桶可在本次48h花$9；仅候选，未签发，已交luna修。

候选wt-liq-v2-blockend-r2-20261014 commit d7805029b5170877693f9017c0bb194ad737c8c7，9文件/738新增；配置日3USD/固定172800s/6USD、LIVE default=false。加入持久UNKNOWN/pending与最近50结果、签前source/预算、live block-final及ABI三倍gas下限。
三级原AMD测试7/7、live门禁1/1、LIVE_STOP1/1与cargo check成功是其原实际输出；二级未把绿色测试替代预算口径审查。完整原SHA/测试存AMD自有stage evidence/，root只读核了实际反例日志。
核心问题：rh_ctl/src/v2_gas_budget.rs reserve将epoch=now.div_euclid(172800)，属于全局Unix双日分桶；本授权从激活起48h不是该桶。13日23:50/14日00:10/15日00:10各3USD，总9USD、87600s，本实现逐次接受。
原版Rust真复现：AMD evidence/budget-d780-unix-bucket-repro-visible.log，baseline accepted total=$9.00 elapsed_seconds=87600 unix_48h_buckets=[10369,10370,10370]；test exit0；原完整suite含probe8/8。manifest d780-baseline-source-sha256.txt含原commit和全SHA。未生成真实订单。
后续：同受控/root/v2_gas_r2_direct_luna已接固定持久activation_start、到+48h停止、全信封成本≤6、UTC日≤3、clock回拨/重启/未知来源拒；修前原证保留、修后重跑。并接真实报价源node/remote/块末hash锚与小时AB，原opportunity emission仍NOT_WIRED。
17:48Z短单提醒63657；当前不接受V2整体就绪，不部署、不签发、不因工具未备自动延期。此ESCALATE是具名风险记录，无需一级重复批准修代码。

17:58Z c2更正版本验收：`7cb152aa2299bd4aaaeaec427dfba5759f4b08ce` 已改持久 activation_start→+172800s 单信封；不自动换桶，UTC 日3/全信封6；缺源/回拨/重启冲突/过期拒。原d780的$9反例保留，不撤销历史风险记录。
c2 SSH 原读 AMD `budget-activation-window-final-tests.log`：10 passed/0failed，含三UTC日边界与精确48h到期/重启；`budget-live-final-check.log`实有 Finished dev。本地 config/budget/tests SHA 分别0c44d8f4/03ce5c3b/659247db，与远端manifest同；runner后续provider任务继续修改，原997647da阶段SHA不充当当前HEAD。
接受固定预算模块与上述测试范围，不接受整体V2就绪/新机二进制/实际费用结算。候选LIVE=false，activation/价/源UNKNOWN仍闸断，无授权执行。
provider9a82d53a c2原读AMD atomic/regression.exit均0、provider2PASS及既有block-final回归1PASS；阶段仅Address V2 reserves/mock，自动调度/已有V3/V4同hash完整证明尚缺，下一单SOURCE-DISPATCH已派，18:25Z收口。
