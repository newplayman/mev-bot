# T346 record-only接线阻断与最小范围方案（仅设计，尚未实现）

1. 已证阻断：真实main包导入namespace sender冲突；flat API要求(context_factory,config)，gen只传cfg；预态无最终指纹；真实context_reader缺失。T346两case原证见REPORT，0RPC。
2. 建议A：gen侧独立非签名adapter/reader，原t2 provider及钱码字节不动；先做字段→既有真实读取函数→物理请求数/6s关键链映射，明确source独立性、STOP与区间gap语义后，再报精确文件/行帽实施范围。当前≤80/35余量3/1不能宣称装得下。
3. B：保持现scope，无新reader/loader适配，资格维持BLOCKED、≤24预算封存；不再派执行器重复相同早拒测试。A优先，T347只读设计可在现授权内继续，不据此启动实现或扩大RPC方法。
4. 需一级裁接线范围：新gen reader/adapter是否纳入；若证据表显示必须改provider STOP/mode/独立源/paid方法，则另列t2用户原文或运行批准，绝不把LIVE_STOP写false、删除ban或借旧账填未知。设计未齐前不求泛化放宽。
5. 过闸顺序：具体scope→v3写码→非作者high/指定真实输入golden→同CLI0RPC全路径预算trace→一级核≤24窗口→新机无key真实readonly→逐SHA终审→≤30min影子；LIVE保持off。

## T347设计任务要求

- 只读本地源码和已有原证，不RPC/SSH/API，不读任何key；不修改业务文件、不构造“全PASS”context。
- 优先复用现有只读helper，指出可直接调用函数名、参数、所在冻结SHA，缺实现明确MISSING，不能把字面量True/False/0当事实来源。
- loader方案必须实解namespace冲突并保持gen research优先；不得用sys.modules伪造sender常量。factory双参与(status,transaction)包装都要有明确适配点。
- 指纹须满足完整final seal仍覆盖unsigned tx；避免先预封误当最终seal。先解释既有函数执行顺序，禁止加算法。
- 独立源：provider仅接受publicnode/drpc且必须不同于trigger source；ban不动。不足就UNKNOWN，不提出换端点绕ban。
- STOP：只读影子不签发的模式能否用现provider契约，先作源证核实，不擅去掉任何STOP检查。
- gap：明确原ctx.gaps使用的候选区间与历史gap账本的联系；全局gap数原样保留，未知区间不填0。
- RPC：列真实方法、次数、顺序/批量是否物理1请求、重试0；现paid仅call/head/logs，其余方法未授权。≤24与≤6s只给有调用路径证据的数，否则UNKNOWN；不要用公式猜完整路径。
- scope：优先只改gen s0_candidate_loop与新非签名adapter模块；如需schema/helper/paid/provider/consumer变更分别列出，未批准不写码。mode可以是已支持配置，不能臆造CLI flag。
- 交最小范围方案、原证字段表和BLOCKERS；这不是再次验收同一B产物，也不是业务修复轮。
