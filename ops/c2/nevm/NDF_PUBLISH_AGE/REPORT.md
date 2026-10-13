[DONE] ND-F发布年龄离线诊断验收；不作七天路线终判
核验UTC：2026-10-13T14:33:18Z；agy medium88638/88964退出；父级实际复跑exit0/边界fixture通过。
- 两输入SHA与C031一致；fixed至13:44:20Z；records3649/error7/dup0/malformed0/numeric3642精确对齐。
- 原collector prequote-fresh3637/stale5标签保留；numeric年龄严格fresh3595/stale5/UNKNOWN42。
- 42条negative prequote age最低-164.434ms，原因UNKNOWN，不宣称“sub-millisecond jitter”。
- Core→capture及Core→row发表：均fresh548/stale3094/UNKNOWN0；548/3642=15.0467%参照既有2000ms阈值。
- publish-age中位5118.601ms/p95 16743.311ms/max83222.964ms；block→row中位7084.449ms/max89690.772ms。
- 原正measurement1、prequote fresh正1；capture/record-publish fresh正均0（不把200/300两个size当2事件）。
- block48435936 capture age80730.307ms、record age80732.692ms、block→row82079.692ms；名义正测量发表时陈旧。
- 这只诊断发表时信息时效，不证明可成交/利润、历史因果证伪或链关停；wire pin与我方收益仍UNKNOWN。
- 父级<30行小修：未来负龄>0.01ms UNKNOWN、缺block time不沿用上行delay、空分母None、正值不硬编码、删无证负龄归因。
- 边界fixture实跑：未来10ms/缺time→UNKNOWN；缺block时延None；正值实际取数据；原数据548计数不变。
- 不改在跑collector或原raw字段；后续日报可并列prequote/capture/发表年龄，不能把原3637说成实时可用。
- 证据NDF_PUBLISH_AGE/SUMMARY.json、publish_age_diagnostic.py、c2_rerun、c2_boundary_checks、REPORT.original。
- 新增RPC/SSH/HTTP0，原始数据仅外置盘；N-D按10/19计划只读继续。
- 下一项：N-E明日终裁离线核验脚本预演，覆盖缺槽位/错误价/重复及链成本未知，不运行网络watcher。
