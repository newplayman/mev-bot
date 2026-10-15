[DONE] T160 漏唤醒碰撞修复已实测；残余时钟3行收紧后，独立high实际续跑。

2026-10-15T04:50:47.338158+00:00。T159根因与独审拒收已报一级：worker抢写ENDED无exit_code，watch校验拒+guard同名open x失败，未有双投递回执；现在不靠伪ENDED完成信号。
- root新增25行worker_supervisor.py，实际OS进程exit写worker OUT之外唯一control/PROCESS-EXIT，worker只读未知控制目录/不得写；同一supervisor wait超时会终止自有worker再通知，未处理资金服务。
- 实际碰撞测试 DATA/supervisor-ended-collision-test-b0tvnw44：stand-in worker59253写COMPLETED假ENDED，supervisor仍exit0、canonical外置proof记录workerexit0；两渠道返回[0,0]，本会话实际收到自投通知。测试是stand-in非Gemini任务，旧伪ENDED未删。RESULT.json与真实dual receipt留证。
- 原独审runtime无PASS，source残余时钟仅静态疑点经root实际原方法AST轻核：previous1000/start1020/return1010，旧错误更新head510/time1010。root在独立observer WT加3行拒succ<start，新返回None保head500/time1000；正常1020->1025仍head510/time1025。原件DATA/observer-clock-root-tighten-cpq6b02h/ROOT-REPRO.json，非完整class/producer。
- 仅observer非真钱source3行小修提交1980a784e7ce133cdc97e992e6a1d5b1b962f50e，parent6a7afe，source68fa9266679252b7a456da24f4ebf9494a6f0ef6a070cc30d9c2cf68fabe53af；不重开第三作者轮，不改paid闸/阈值/RPC/状态定义。
- 独立high第二质量机械修构造接口+新3行差异已实际派worker60525/supervisor60524，新OUT/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-final-mechanical-independent-vsht5zmb，control/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/supervisor-owned-observer-final-wx_6b7fj，截止2026-10-15T04:58:02.359616+00:00。明确实际位置参数gate/out/runtime、禁写所有完成文件，原12测与小反例须实际stdout/exit，不采预填JSON。
- 仍本线单槽0网络/生产/密钥/签发，不占RH/不烧codex三级；完整成本UNKNOWN、设计审/付费试跑未批准。R5最后209余91/24未用、S1 ff/caeb不变、新机observer209868停、LIVE未放行。
下一独审完成即验收；若部分继续按实证收口，再开能改变费用闸的slot0并MC3新优化scope，不无限重跑旧审计。
