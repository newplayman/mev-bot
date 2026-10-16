[DONE] T446/T447/T449 并行窄单已实际派发，派发不当完成。

- T446 gemini-3.8-flash/high 档1第1次 actual43469，spec SHAe0c7c5d07577a0a8ddae2f482b4e9f6957dfe358d37cd9104e050e915ac26481，ROOT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t446-calldata-bridge-20261016T100900Z/evidence-20261016T100900Z；20min检查+退出守护齐。
- T447 gpt-6-luna/xhigh 档2第1次 actual44990，spec SHA9e279538b5350c3228a72bee3e7526a3020ad4d1af919625ce0696a1368889af，ROOT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-20261016T101012Z；20min检查+退出守护齐。
- T449 gemini-3.8-flash/high 档1第2次 actual49143，spec SHAeb535140389d853067c49371fc099366c51911b1768802352bf72aba76d28a7c，ROOT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t449-calldata-bridge-agy-r2-20261016T101323Z/evidence-20261016T101323Z；20min检查+退出守护齐。
- T446第一档首轮43469上游INTERNAL500/grpc2/error_id2af826eb…退出，仅589B/OUT0，不是工具审批拒绝；唯一同档T449已实际起49143，再未达标按v3升luna xhigh，不第三次agy。
- T447是T1J10:08新增范围：rebase SMOKE最终native+接同一离线桥+实际生产提交调用图；R2组件已收，不作未批第三轮重写。完整A审待三项齐后一次交；用户批量草稿仍NOT_READY。桥首轮失效导致输出路径改T449，已给R3工作树附透明控制通知，桥没交前仍fail-closed。
- 原输入实核journal只有摘要/金额，不含legs；联合真实event与冻结Rust编码规则最大可证重建，禁止猜每腿minOut/状态；sha/bytes须100%才可喂POSTHOC/最小sender。原签名哈希是合成key影子摘要，不含签名原文/生产key。
- 影子持续跑，不修改重启；2条research would可计T1J判据但收益未实证，0真实发送。
