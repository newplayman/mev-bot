[ESCALATE] T342：T338 原件部分验收，37 笔完整状态仍 NOT_READY

根验收时间：2026-10-16T02:52:23.494095+00:00。作者 gpt-6-luna effort xhigh，第二档第 1 次，PID99692，自然退出 rc=0；作者 review 为自审，未冒充独立审。

冻结候选：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-state-layout-luna-20261016T021614Z/evidence-20261016T021614Z。MANIFEST SHA 7da8feceeabcff020b5b0d2b407b1ca41c6eb264288cb3fb9ed9fb9870d5e407；53 项全核 0 差，根聚合 ad9f1685e53c97da3290cf8167f767f1c7b6df94dd40439937bafdf0d52493c9。抽取旧 raw 3 条重建 request/response SHA 与 id 均一致；新 AMD raw 待末轮独审核。

append-only 新模块原路径 8 项测试，根在新外置目录阻网复跑 rc=0；删除调用扫描无命中。首次根测试框架误把 socket 类替换为函数，ssl 导入 TypeError，失败原件保留；改为仅阻断 connect 后复跑通过，未改候选源码。以 ROOT-T338-INTAKE-v2.json 为准，初版只作审计历史。

仅部分接收数据和窄修：V4 13 池 base/+1/+3 与 13 receipt 提交保留，但部署 StateLibrary 源 SHA UNK2026-10-16T02:52:23.494095+00:00N，+3 布局未证明，匹配 poolId 仅 1/13，金额边界 n=1 DEGENERATE，bitmap/ticks 缺 13/13。不能据此认其他 12 池不存在或路线错误。37 人口分母保留，state-data 4/37、adapter/tax/金额窗口/quote 均 0/37；6 fee getter 的单位和模拟差仍 UNK2026-10-16T02:52:23.494095+00:00N；11 PoolKey 计划未执行。原 receipt 采集 rc=3（pool_rows 未定义），13 commits 留存，后续只读汇总 rc=0 不替代采集失败。

已派 T343 非作者 agy2 high 第二轮/末轮独审（只读新 raw、0 新链 RPC，非第三审）。业务 NOT_READY 不自动等于无交付；独审仅可决定数据/窄修组件是否接受，不能放行生产。影子 v2 独审 T341 优先继续；旧影子 STOP，0 key/0 签发。

证据：ops/c2/liq/t342-state-luna-intake-20261016T024626Z/，含作者原件、根 SHA/扫描/测试原输出。
