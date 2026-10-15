[ESCALATE] T166 拒12188退化轨迹与低估成本，机械字段修复后20+2实际轨迹完成，独审在跑。

2026-10-15T05:46:10.674851+00:00。canonical worker12188 exit0/双投递正常；原probe_exec外层exit0仅证明脚本执行，并不证明预期块数。
- 原probe给obs.cursor=101是无效新增属性，catchup实际以last_processed_block=0初始化，首次0请求；随后实际处理121/122/123共3块，却按2块外推$.3888/日与$.1812余量，拒此费用/非退化结论。
- 原件保留。root≤30行机械重放新OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-catchup-root-field-fix-hgggjti3：只替换真实字段、唯一输出路径/open x，增加真实socket计数；外层实际exit0/source1a71e88未变。
- 实际cursor101→121→123；catchup20块=head1/getLogs1/MC320，随后2块=head1/getLogs1/MC32，socket尝试0；raw SHAa3b31ee1e14d816ee16ce5fa9ccf04b433310122ef805b326bfaa4ad7ff4bf76。此为固定时钟MockGate仿真，不证明网络吞吐。
- 更正正常条件模型：43,200块/21,600 poll，H21,600+G21,600+B43,200=86,400次=1,728,000CU=$.5184；若另计保守bootstrap49次则$.518694；额外20历史块按本trace22请求加计则$.518826（不能重计当天块）。失败R需求未知。
- aggregate余量非各方法通用：H帽21600无额外head预算，G帽21610正常只余10次log重试/追平；不能称“余8551次全可重试logs”。95k帽只限费用并可提前停，不保证24h跟链。此处待独立复核，不宣称全成本准入。
- 新独立high15102/supervisor15101实派，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-catchup-cost-independent-ae9qlt_m，截止05:49:35Z；第二质量只核同源码trace/成本一页，不改生产/源码/费帽。单槽。
- S1 ff/caeb与真输入阻断未变，新机observer仍停；R5最后209/300余91，24未用。完成独审后交一级设计审，不自行恢复observer/LIVE。
