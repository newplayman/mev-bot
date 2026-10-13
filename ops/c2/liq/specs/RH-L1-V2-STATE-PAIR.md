unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是c2-liq三级agy gemini-3.8-flash-medium新独立数据任务（非旧causal第三轮返修）。WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-l1-v2-state-pair-20261014，基线4faa8f14。本短单截至2026-10-13T21:57Z，≤20min；L1 01:30总报。只做纯V2实际路线样本库存与至多1个完整state-pair利润翻转；旧混V3固定case已经两轮部分收口UNKNOWN，不改旧classifier/causal脚本。
硬线：不删除任何文件/PID/tmp/cleanup，不新feed/WS/实盘/签名/钱包/key2/auth/生产锁/服务/节点~/rh/路由器；代码重活AMD d3-111-claude，只家庭自有RH http://127.0.0.1:8547，禁止所有外部RH端点。Mac编排<300MB，外置artifact；AMD nice10≤2GiB threads2，总与其他build≤8GiB；全局≤4 RPC/s，最多新增150次，只历史闸target<=syncedhead−100且非初始resync。每请求检查真实UTC deadline/STOP；原始请求/响应append新独立目录留存，源SHA/exit留存，长计算后台job+PID/截止，不模型陪跑。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
输入已有stage /home/d3/mev-research/liq/probe-join-hour18-20261014/stage-backlog：op_traces_raw.jsonl1140行（60重复）+supplement100行，先真实去重1180校验。原77,218仅四Swap topic条件全集，不是全市场套利。raw_headers160与三小时18 feed在既有父stage，逐个核SHA。本任务禁止修改输入或覆盖原summary/log。
任务A库存：从真实receipt/callTracer只筛2/3/4条V2 Swap连通token loop、所有相关dex均V2、没有未建模V3/V4/hook混腿者。先报告每层实际数量、排除原因，无样本照实；金额/顺序/token身份/fee/actor边界均从raw/log/trace派生，不使用旧is_closed_loop flags。receipt hash/status/from/to/实际CALL.value/error缺项UNKNOWN，不能默认为0；ERC20与native分离，账外本金/借还/利润缺闭环不计套利。
任务B ≤10个固定真实V2-only样本，优先同窗低lag候选，actual相关header+timestamp至少±3.6s误差界，不能clean>=某高度/txrow跳seq=gap。raw receipt/trace证明route每legtoken/amount、pool身份factory/bytecode/registry证据来源与费用来源，不把RESOLVED字符串当官方验证。
若至少1实际纯V2可闭环：只对最多1–2样本查询其同pool真实先行mutation候选（局部<=20blocks getLogs，每rpc原响应）+trigger/arb prestate diff。实际所有相关V2 pool的pre/post储备/fee/借还量均完整，按实际路线输入逐腿精确整数getAmountOut（实际fee），trigger前不盈利、trigger后盈利且全池canon无中间未解释变动，才strict。固定案例收据金额缺失/fees缺/slot缺/金额0/状态失配/另一pool未知必须UNKNOWN；不使用字面量收益/输出/恒定还款猜测。无法证前负后正就交原状态与具体阻断。
Feed只复用三封口gzip流式join同boot CLOCK_MONOTONIC，保存匹配原行hash/ref。两端或interval/gap/backlog不确定保持UNKNOWN；256ms旧V3案例处backlog不能纳正常reaction。本单最多交纯V2一条高证据case，不全市场扫描/不拼P4旧p50/不把obs=0相同frame叫真实反应0。
独立新tools/rh_v2_state_pair.py + meaningful实际判据拒例tests（无突变、真实fees缺项、另一池状态改变、收到hash错、不闭环）即可，不重写通用旧分类器；如果纯V2数量0可只交库存与实际原日志，不为做出结果扩大token/hook范围。
报告≤30行首[DONE]/[ESCALATE]，必须原输出/数据SHA/端点/实际新增RPC/外部0/key2未用、各层库存与排除、固定raw路径与strict/UNKNOWN及PID/exit；源码小样本实际跑，commit自有文件。禁止询问Proceed、计划不算交付。
