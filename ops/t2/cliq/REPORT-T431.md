[ESCALATE] T431 POSTHOC-lite R1仅离线组件部分收，3根反例REJECT；T432 luna xhigh第2次已实际起93998。

- 原14tests根复跑0，7105行would0/RPC0，真实成功率UNKNOWN；这是数据状态，不作为质量失败。
- 质量阻断(原代码根实测)：真实最终minProfit=2e13直接UNKNOWN(它错误地要求输入先等于1，未按任务变换只读重放为1)；3SUCCESS+3UNKNOWN被分母排除UNKNOWN后写100%PASS(主分母应全would)；作者自设min_n5导致3真实成功被丢成总n0(与用户3条前置不符)。
- 原件及counterexamples ops/c2/liq/t431-posthoc-lite-r1-intake-20261016T092226Z。R2只修只读calldata副本minProfit字段、全would主分母/覆盖率、保留小样本真实n而不加未批硬门槛；其他字段不改，不做前缀/绑定完整版。
- gpt-6-luna/xhigh/档2第2次，实际PID93998，spec SHAf39f988508270c0117c5d6e5eb059d22c49fa0063f28829b9cb1c2724aee44e0；ROOT/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t432-posthoc-lite-r2-20261016T092226Z/evidence-20261016T092226Z，20min+退出守护齐，同单再不达标报一级不第三次。
- T428 v3审定190ef2ae已登记，等用户本人t2选A/B并贴；T426撤销保持停，SMOKE0改码/0写账/0重试。v31d仍待T1J，批量草稿NOT_READY。
