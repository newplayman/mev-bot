unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是c2-liq三级，agy gemini-3.8-flash-high；同任务medium72590首轮真实质量失败升级，非断线/旧parser第三轮。独立WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-l1-causal-anchor-proof-20261014，基线63f776aa。本短单≤20min，截至2026-10-13T21:40Z，01:30Z L1总报。
先读RH_CURRENT_TASK.md及本文，本文审查意见优先。硬线：禁止删除所有文件包括fixture/PID/tmp；不新feed/WS、生产服务/锁/钱包/key/签发/节点~/rh/家用路由器。只AMD d3-111-claude家庭自有RH http://127.0.0.1:8547历史trace，禁止外部端点/key2/auth。预算新增≤100RPC，全局≤4/s，每请求核deadline/STOP；nice10≤2GiB threads2，与Rust构建合计RSS≤8GiB。原数据append留存，Mac仅编排<300MB，不全历史扫描，不转派。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
根因c2实际反例：evaluate_causal_counterfactual_case1(Fake)返回trigger pre=post=arb pre同slot（未发生任何池突变），仍strict_causal=True，因为post利润用字面量119367822841244356而不是out_weth_post。必须加此真实调用反例测试。原tests只比较本地两个字符串、tick test仅dict文字，未测判据函数，不能当拒例。
实证日志/summarySHA本地远端同772111ac/b35f71f3/exit0已核：calls_made=5，报告4错；registry真实18797不是4845；原raw prestateTracer response未保存，不能以摘要当raw。必须按实际source同SHA重跑且保存method/params/result原响应+源码manifest+exit，标清端点5之前的增量。
优先只收口固定Case1，不修通用classifier人口：trigger7168a67a...16d15 block87709065 idx22，arb54c41b9e...ac235 block87709066 idx2；V2 8803c117...1c4d，V3 52e65b17...71ca。从真实receipt/callTracer解码输入297762206、V3 repay119203137827210416和利润/回调，不写死作为判据。实际V2 pre/post数学已c2算吻合，但独立V3腿状态前后/中间更新完全未证，不能借实际repay恒定推假反事实。
获取固定两tx prestate diff或非diff必要槽、V3 slot0/liquidity/ticks范围、token0/1/fee/factory/bytecode绑定。只有双方全部相关池前后状态足够且trigger到arb无未解释变更，按真实路线fee经济保护完整反事实pre≤0 post>0才strict；V3无完整quote范围则返回UNKNOWN并列原状态/具体阻断。不要为完成而声称同一V2slot排除了全部干扰，固定还款允许的条件必须独证。
V2公式post必须由数据计算且和真实receipt输出核相等；缺slot/value/status/hash、failed/reverted子call、pool不绑定、zero/missing金额、V3state变化/缺tick、无利润翻转/无突变全部拒为UNKNOWN/非strict。不要把all_pools_bound=False且只token入账当strict闭环。
50候选/1180去重不是人口证明，本轮不必修此前cashflow parser/统计，冻结原3/50为未验，不认strictn1。只固定case及至多另一非积压高证据case，无法做完负结论可接受。反应统计仍UNKNOWN，256.817467ms backlog不能当正常reaction，gap不能从txrow跳seq推断。
报告≤30行真正总行数（不另加长正文绕过），列真实raw状态路径/hash、源SHA、测试名和原输出、exit、实际RPC增量/外部0/key2未用、修复前后counterexample、strict/UNKNOWN范围。仅commit自己的脚本/tests/report，原工件留存；最后汇报实际执行器/后台PID不凭退出完成。
