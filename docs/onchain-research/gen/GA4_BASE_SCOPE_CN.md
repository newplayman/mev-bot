# GA4 Base 崩盘波剩余状态核验

## 范围与方法

- 目标仅为 Base Morpho 2026-10-08 15:00–18:00 UTC 冻结波；事件总体 1,369，不外推全周或其他波。
- 从 GA0 `events_rawall.jsonl`、原始页和 manifest 逐文件 SHA 重建身份；校验 txHash/logIndex、market、borrower、block、txIndex。排序为 block、txIndex、eventId。
- 30 个 GA1 事件的 90 个 δ 点仅在原账本中按完整方法/参数、请求与响应 ID、body SHA、返回原值及 block timestamp 重新绑定后复用；忽略旧派生 `record_seq`。
- 新点在事件块后 δ=1/2/3 的 exact block 读取 position shares/collateral、market、params、oracle、IRM 与 block timestamp；按 Morpho Taylor 和虚拟份额整数公式算借款资产/HF。
- 每个请求先在共享 journal 锁内预扣并 fsync；独立 request ID 与完整参数、request body SHA、response ID/body SHA 记录在本任务账本。429 即停。

## 结果边界

- 独立原件核验确认 1,369/1,369 事件和去重身份；缺字段或原响应不匹配拒绝纳入。按 2,500 RPC 上限停止时，checkpoint 有 137 个事件、407 个新 READ δ 点、1 个 UNKNOWN。
- GA1 原请求重验的 90 个 δ 点（30 事件）另计；总计 498/4,107 δ 点有状态或 UNKNOWN，3,609 点未查。只覆盖本窗口，绝不按比例补齐总体或外推全波。
- 新阶段 2,500 RPC 已预扣 60,820 CU；共享 journal 累计 174,031/800,000 CU。美元 infra 成本没有费率证据，仍为 UNKNOWN。
- HF<1 才进入有限 exact-block 报价候选。本批核验未提供完整退出报价、gas、失败费用或执行证据，净收益 UNKNOWN；当前报价不替代历史价。
- RPC/CU 是请求预算与实耗证据，不等同美元 infra 成本；infra 美元成本、G015 可达净利/infra 比及爆发期权均 UNKNOWN，不能据此判推进或放弃。
- 未检查/排除项：不同市场/块未做报价；没有完整三波/全周样本；查询外的同块先后份额与实际捕获量不推断。目标全量 δ 状态未完成时，剩余保持未查。
- `out/manifest.json`、`out/rpc_ledger.jsonl`、stdout log 和本报告记录数据与代码 SHA；失败 RPC 原样留账。产物根目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga4_base_scope/`。

二级有界验收 T197：只接受本次原件及父独立核验的407新状态（144清零/263健康/0不健康）和既有90状态；verified union497，加1UNKNOWN为498观察点，余3609未查。父2500请求SHA/params/PRE过；其中2499响应有ID、1空响应未验证且保持UNKNOWN。原collector/audit未逐事件δ绑定或重算HF，父将HF改0仍获VERIFIED_FROM_RAW，所以该通用代码/测试不合入，原子树保留供审计；原codeSHA仅采集版本provenance，不表示执行器验收通过。现有137事件checkpoint覆盖不等于完整波，原计数3696仅checkpoint缺口，合并旧90后为3609。原期限已过及2500RPC用尽，不追加采集/模型返修。60820CU新阶段，G-A累计174031CU，净利/全波胜率/G015仍UNKNOWN。

父最终数据验收（T216，原轮截止13:14:41Z）：U26D collector3302494于13:14:42Z rc0，guardian回存两目录rc0。完整offline audit VERIFIED_FROM_RAW_AND_RECOMPUTED，3874当前ledger请求/15cache逐body、参数、ID、journal绑定过；1旧orphan保留。实际3388/4107已验证点、719未查：2596健康/792清零/0不健康/0UNKNOWN；继承497在内。1130事件有至少一点，不能外推剩余239事件或完整三delta。旧停止分支只计READ导致coverage缺口3610不正确，父以语义审计修正为719。两父原件样例利息894470raw/债务1raw/HF151245761000000000000000000及shares0通过独立整数复算。CU最终Mac258063+ATS15902=273965，全GA4累计160754CU/6375PRE（1旧orphan）。本轮无可清算点、尚有719未查，净利与G015经济定档UNKNOWN。按一级11:10Z扫完授权另派GA4 remaining，只补既有719点/继承原预算账，远端新截止见TASKS；不延长已停止原轮、不追加代码复审。
