直接执行到交付，不要只出计划、不要请求确认。HOOK-M2阶梯v3第一档agy2，model gemini-3.8-flash、原生effort high、mode accept-edits，第1次。每单20min硬限；明确部分交付和缺口，不用计划冒完成。本轮只读/离线准备，不是修改生产/交易授权。
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3。只允许读既有ART/本独立WT相关源码，控制小文件可写本WT，全部大产物/计算只ssh d3-111-claude AMD /data2/c2-nevm-hook-m2-20261016T0455Z/自己的子目录。nice>=10(建议19)、AS<=4GiB、每单-j1，0key/secret/钱包/签名/广播/部署/资金/LIVE/~/rh/生产服务操作/节点设置/外部数据API。禁删任何文件包括pid/fixture/TemporaryDirectory/rmtree/unlink、禁宽ps、禁改他人分支/原件。不要git提交/不要再派代理。只读自家节点只由S3单独执行；S1/S2本轮0RPC。
已证M1=/data2/c2-nevm-hook-m1-20261015T191900Z/r2/（C2-RESULT.json/C2-REPORT-HOOK-M1.md/C2_PROOF_AUDIT.json/rows.jsonl/hook_summary.json/raw_req/raw_resp/requests.jsonl）。父级C057 gross-floor254.663354858/day，全赢假设、非收益、上界UNKNOWN，不能拿竞品620当我方上界，80P双证/30扣floor正。Top5地址按hook_summary.concentration_union.top5.hooks，跨hook交易并集去重，不能相加重复金额。ReturnDelta权限位只表明能力，无ReturnDelta不自动证明标准数学/无access。
K1原件S=/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z，RESULT SHA049cfe0ba0a1b35d0a9c19e692aef9d166b5f57d7a71cb71ab8d48bbfe2fc14f。route_exec_rows仅491新行，旧657必须按S/pipeline_lib.py/srcstore.py/route_src.py与原ROOT/MULTI重建或复用旧spot缓存；完整1148K1不漏旧行，旧raw来源seq带命名空间不能当新OUT seq。S/REPORT-K1-7D-SONNET.md给UTC拼接/分层权重。ROOT=/data2/t1-fastline-capacity-20261015T100509Z，MULTI=/data2/t1-fastline-3day-20261015T114336Z。只复用数据不重采普查。
反造假三条：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近0、某档n过小时显式标DEGENERATE并排除出总判，不得混入总裁决。
通用交付：REPORT<=40行、RESULT.json、逐项rows/evidence.jsonl、manifest(输入/code/raw/输出SHA/UTC)、实际命令和有限复跑输出，报告首句$/天区间及未知；区间必须标明minmax/IQR/情景/样本，不伪造置信区间。UNKNOWN不当0，竞品金额/全赢容量/我方收益分列。短任务做完退出，若真长计算先留可运行脚本+小样本+资源/截止再报父级审起，不擅自开无界后台。总执行窗口不超过本轮6h，但本短单20min必须交。

你的唯一任务：HOOK-M2②Top5 hook逐个建模分类，子目录S2/，本单纯离线0RPC（S3负责current-tag采证）。
用M1已有权限位/PoolKeys/runtime code与raw、P对证/回滚trace和本地相关源码作证，每个Top5给完整地址、低14位逐位、ReturnDelta/动态fee/访问控制/白名单证据、代理/升级识别方法及已知/未知、已测自己身份P对证数量/净正金额(多hook不重复相加)。源码若本地存在给文件SHA与行号；没有源码按字节码selectors/调用链，未知不造源码语义。transferFrom revert不能直接证明access blacklist，权限位不能自动推出标准V4报价。
三选结论可附UNKNOWN证据不足：标准V4数学可报价(须动态fee/delta及call路径证实)/需逐hook建模/当前不可做(具体可复核条件)。设计后续最小反例与只读验证，不在本单发送RPC。current-tag runtime/代理slot证据由并行S3落S3/hook_code_current.json与evidence.jsonl；若在交付前可读则核SHA补入，不等待忙轮询；否则明确DEPENDENCY_PENDING，不伪称当前代码身份已核，不算普通质量失败。20min内先交离线实物。

父级首轮验收PARTIAL/质量失败1；这是同任务agy2 flash/high 第2次，不是新任务。原S2目录原封保留，只新增S2/r2/。20min硬限，继续纯离线0RPC，与S3隔离。只修以下可复核问题并交逐hook真证据，不重写市场结论：
1) 首脚本has_delegatecall=0xf4 in code_bytes、SSTORE/SLOAD同法是原始字节搜索，会把PUSH立即数/metadata误当指令；改为逐opcode带PC跳PUSH1..32(含PUSH0规则)的解析，分离可执行runtime与Solidity metadata(CBOR length可核)并披露解析限制。报告实际DELEGATECALL/SSTORE PC列表/附近指令片段与字节SHA。即使发现DELEGATECALL也不能直接判代理；EIP1967全零也不能证明不可升级。fixture必须含PUSH32内f4/55/54与真实f4，保留不删，证明旧法假阳性被纠正。
2) 报告现有hardcode“37笔均transferFrom=代币授权缺失”“5hook均含DELEGATECALL”等必须改由实际变量输出。transferFrom revert只支持调用失败，需trace失败节点/调用目标/selector/returndata证明，授权不足/余额不足/allowlist等根因未证则UNKNOWN。不能提议注入余额/allowance来证明生产可达；可设计隔离诊断但绝不当自己真实身份路径通过。n=0不等于路线不可做，标当前测量未证/阻塞条件，不升级永久否决。任意一次身份成功也不能证明无全局访问控制，限制到该block/route/identity。
3) current代码依赖S3/hook_code_current.json已落；须对齐S3 requests/raw SHA/代码hash与anchor block、header timestamp。注意可能是复用R2的固定旧anchor，不能把固定历史tag冒当前latest身份；准确报告anchored snapshot年龄，真正当前身份不够就UNKNOWN。S3仍在采，不等无限循环；只读已完整JSON且记SHA。原M1 current/historical区分。
4) 现反例“标准常数乘积静态fee=0/3000”不适用于集中流动性V4；换为明确tick/liquidity/fee/ReturnDelta前提的标准V4 swap模型对照或仅写缺证，不造已验证偏差。ReturnDelta权限表能力不证明已实际介入；动态fee标志不单独证明每笔beforeSwap覆盖费率。给每hook最低生产准入条件、实际已证与未知，不要求本轮补所有源码反编译。
5) 复算Top5去重$/天只用父级C2_PROOF_AUDIT/C2整数floor或实核raw P对证，源row按tx映射，gross-floor/竞品/全赢/实得分列。脚本结论数字不得写死，manifest最终源码/输出SHA要与最终文件吻合。首轮末log列SHA与manifest已不同，验收以原件SHA，不用旧log代证。
交REPORT<=40行/RESULT/rows逐hook/evidence/manifest/fixture输出，必要UNKNOWN完全允许。父级按数字原件验，不凭你自判；再质量不达标按v3升luna/xhigh，勿自派代理/提交git。
