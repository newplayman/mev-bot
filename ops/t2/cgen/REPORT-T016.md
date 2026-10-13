[DONE] 一级12:56Z补充已纳入P1第二轮spec/验收（2026-10-13T12:56:51.251182+00:00）
- 每poll无条件HB（含head/lag），hourly_summary独立节流，head失败/408/429/budget/刷新异常覆盖；不以写HB伪装cursor进展。
- 真实Gate约84KB MC3→408后更小payload验证，原blockTag/结果/查询范围保持；一级实测与二级旧小call诊断区分。
- 12564 high/守护13686仍跑，当前源码run尚有10s gate，不能报本项已实现；追加spec与DATA/WT ADDENDUM供收尾，二级验收不漏。若交付遗漏，停止写入后<=30行小修，不第三轮同spec。
- S0 medium9149/9520仍跑；本轮未改三级正在写的source、未动生产/部署/资金。两机c158保持，P1最终deadline10/14 00Z。
