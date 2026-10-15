[DONE] T172 R2两作者轮部分收口，root26行差异收紧/同SHA16测通过，独立high在跑。

2026-10-15T06:10:58.594372+00:00。28800实际print timeout，未交REPORT/RESULT/commit；两个test_run原件第一16测1fail，后16/16/test_returncode0。旧probe在伪fee拒绝处exit1是预期异常未捕获，不把该exit1称五项全过。
- R2作者实现短锁、RPChex/UNKNOWN可补证/fee重算，但mandatory blockNumber又改optional，仍有已核tx新事件被忽略；首版未完全收口，不做第三作者大改。
- root17增/9删=26行小修（修前后原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-r2-root-tighten-cyz94lku）：mandatory BN、恢复exact schema/fee int排bool、截断拒、已核tx新log仍追加与恢复、重复resolution比较真实receipt数量字段而非只比总费。
- 原两文件AST禁删0；root实际unittest16/16/0.073s、外层exit0、未扩大其他套件。组件实际行数较原目标增加，ROOT-PARTIAL-CLOSE如实记，不声称180行内。
- 已将两文件冻结提交e827c3fdd5d8c459eb5dca00628584f60a342dbc，模块SHA1e48b48c384b68c234f90fa89387fddcef5c2d6169887ff3ab9de1c3eac07ddd、clean，主observer/paid/S1未改。
- 独立high35148/supervisor35147已实派至06:14:23Z，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-r2-independent-9ffzjjji；只审同SHA16测+root增量4组反例/同tx多log块号绑定静态缺口，不改码。单槽0真实RPC。
- 组件仍未接observer或生产drainer。新机停/费用条件式未放行；R5最后209/300余91、24预算未用，S1不放行。
