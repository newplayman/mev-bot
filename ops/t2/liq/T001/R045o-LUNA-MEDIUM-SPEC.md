unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你已是三级codex gpt-6-luna medium，直接本地执行，禁止再委派/MCP/Gemini/agy/其他模型/子agent，旧ROLE/T2_NAME父历史身份不覆盖当前三级指令。Codexquota错误立即停。
R045o：同块A→B→A夹层交易结构只读测量，40min完全离线。依据R045用户授权广泛未触达机会、常设下一项、01:45Z temporaryluna许可。不同于R045c单侧backrun/同tx4hop/JIT：本题检测同一池同块两个端点交易夹第三方swap的结构。仅观察模式，不生成交易机器人、签名或抢跑命令，不能断言操纵意图或实际利润。
安全：0网络/RPC/SSH/feed/secret/env/key3/钱包/节点~/rh/真钱/交易/签名/生产/家用路由器；不下载/安装/删除/reset/forcepush/改他人branch，只本树本题file/外置tmp。R044优先且F缺replay输入尚阻塞，不碰其在线数据/预算。不要改I/L/M/N既有代码。
输入仅P3两份RPC cache及registry固定SHA从Lsummary读取，load_receipts严格去重loader复用I。限定3104完整block-receipt batch已证完整块，单receipt采样不能宣称三tx相邻完整结构。核完整块receipt序列txIndex与blockHash；有任何receipt缺口、冲突、missing/status不明不得完整模式推断，逐桶记录。可以扫其它单收据观察但单列PARTIAL_BLOCK不算complete候选。
1 解析strict V2/V3方向，要求Swap和相关Transfer完整receipt身份，unknownpool/V4/坏padding/malformed/removed/conflict降UNKNOWN。每pool每block按receipt transactionIndex+logIndex排序。候选A-before 与B-middle方向相同，A-after方向相反；不同tx hash且before.idx < middle.idx < after.idx；至少B执行receipt.from/to不同于两端，A身份须两端严格同from且同to，或明确只from相同弱层不得混。
2 预注册保守的邻近三笔同pool swap序列模式，不搜索任意远端配对刷组合数；中间可多笔但优先相邻三tuple，解释相邻指该pool swap而非全blocktx相邻。多个同tx池事件、同block重复前后需要候选去重(池/三个hash)，重复A端复用单列统计。raw A→B→A仅OBSERVED_BRACKET_PATTERN，不能confirmed sandwich/arb；同pool from/to≠实际受益/身份entity。
3 逐候选输出block+3tuple txIndex/hash/from/to/direction/amount raw/pool tokens，A两端from/to并集所有Transfer按token净流−各自gas原生wei分列，不跨币扣，第三方收入不归A。相关receipt坏Transfer/身份未知则cash UNKNOWN而非0。余额/trace/txvalue/WETH/估值无证经济UNKNOWN，不叫攻击者收益、受害者损失；无需计算impact或利润金额估计。
4 分开全部已证完整块/存在swap块/可定向poolseq/结构候选/弱身份层，n<3DEGENERATE不入总判；统计distinctA端receipt身份与pool集中度只限本sample，不外推全链频率或日化。
5 必须production run fixture缓存→artifact：正三笔严格身份方向模式；三笔同方向不是回转；A身份不一致降weak/拒绝；中间同执行账户不能thirdparty；incomplete block不能complete；failed/conflicting/removed/identitywrong/malformed隔离；单tx多swap/重复tuple去重；零candidate与gas跨币UNKNOWN。仅helper/常量不能算验收；真实全量run/summary/SHA/source raw3。
交tools/r045o_bracket_pattern.py、tests/test_r045o_bracket_pattern.py、ops/t2/liq/REPORT-R045o.md≤30、out/r045o/data逐候选/summary/coverage/raw3/source+artifactSHA/实际commandsstdout。raw3不足3全部列加清楚normal负例；源绝对路径行SHA每tuple三个receipt逐字raw字段。git明确本题filecommit/status，完成退出PIDguard通知根，不新派/notify一级。40min绝对截止，UNKNOWN可交。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

