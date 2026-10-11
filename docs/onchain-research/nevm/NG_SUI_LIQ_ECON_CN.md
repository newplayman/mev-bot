# Sui 清算经济收口（T102）
窗口为 NF 冻结30天；逐笔CSV在 ops/t2/nevm/NG1、NG2/ACCEPTED_T102。
Suilend：一级12:00Z接受经济结论，分类放弃（附重启触发器）。
366事件/320交易；按最大3个毛bonus交易整笔删除，bonus−gas日均 99.17 USD。
5%/10%份额 4.96/9.92 USD/天；距50分别差45.04/40.08。
这是已知费用情景，闪电贷费、滑点、失败费和受益地址完整归属未齐；不是完整已实现净利。
重启触发器：单日 Suilend 清算bonus合计>2000 USD时重评；当前只登记条件，未新增系统cron或模型任务。
NAVI：2242事件/2236交易，当前reserve参数标准模式情景；历史参数/e-mode未证。
偿还债务USD×抵押reserve bonus×(1−treasury_factor)，含资产32–34；bonus不是抵押总额或原mark差值。
执行者bonus情景合计470629.05USD，已知gas7608.68USD；去最高3个bonus−gas交易后日均 10647.45 USD。
5%/10%假定份额 532.37/1064.74 USD/天，情景超过50门槛；不是已测可达份额。
NAVI完整净额仍UNKNOWN：历史/e-mode、flash费用、DEX滑点、失败费、设施成本、真实受益归属未齐。
一级12:05裁决：上述情景不足列候选；N-G3 high按balanceChanges复核后再判，当前不判放弃或推进、不启动影子。
NAVI日序列为09:42:25Z锚定24h；当前参数情景中位bonus3.61USD、峰值249506.71USD；非历史实际奖励。
Suilend实际10tests、NAVI实际3tests通过；NG1新60响应及NG2参数4响应SHA/大小独立核。
独立逐事件复算NAVI2242个bonus公式、两协议CSV trim日均；价格为缓存DefiLlama历史mark，非逐checkpoint价。
/tmp/ng1-high-summary 已mv至NG1外置high_t098证据目录，5178bytes、SHA登记t2_moved_tmp_manifest_t102.json；未删除。
原数据/参数证据与独立核验见 ops/t2/nevm/T2_AUDIT_T102.json；两档收口不再追加经济执行器。
Gas/价格更新checkpoint证据由既定独立任务收尾；最终影子闸门仍未通过。

T107：NAVI余额已知subtotal72282.02USD非利润，10/08为49180.49；完整净额仍UNKNOWN。10/08gas中位138.88×，其他1.01×；见NG3_NAVI_REALIZED_CN与NG_GAS_PRICE_CN。
