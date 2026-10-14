[ESCALATE] T104 2026-10-14T14:46:29.183515+00:00 lite 14:41 last_ts 窄修在跑；observer gap E 单次试跑启动中

- 4a325719 撤销冻结：一级14:41明确旧8秒规格有误（首读块时间+5请求延迟；intent后误停；dry不覆盖）。已派原 codex gpt-6-luna high 仅<=6行修订 last_ts/意图前STOP+6秒/返回age/sign前STOP，pins等冻结。SPEC-LITE-SIGN-FINAL-GATE-LASTTS-R2-CN.md；未签名/发单。
- 独立复核 agy medium PID78010/guard78008：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-lastts-independent-6s2fyrhk；stage helper agy medium PID78011/guard78009：.../lite-lastts-stageprep-nra81_2b。两者须等FINAL_READY，不能验旧4a。共luna1+agy2=3执行任务，上限4无下限。
- 旧stageprep61326已核产物存在/脚本，但绑541旧SHA，离线load仅text存在检查不等于执行加载；保留实质内容，已交新helper窄修动态20pins/真实0RPCload/新age判据。旧independent60140的实际finalSTOP反例成立，原文不可出。
- RPC原R5账最后实核87/300余213；本任务目前未增加S1 RPC，gas新账从基线nonce1证明起算。真dry必须所有签前闸PASS且余>=164，才出新原文。最终SHA/dry尚UNKNOWN，新的交付时刻随实际freeze+dry报，不虚称完成。
- observer E代码final770cb093/controller0c606f97/transport02bbac33已抽diff与原始15producer rows，root复跑73tests/0.767s OK。预算core8451481e/107行不动，metadata改变是E pins/标签/确认token。
- 新机14:45:19实核162306已停、cursor52598483/gaps7/source5ead；S0 3696337/908277 cmdline哈希受保护。独立0RPC preflight通过；只读t2未执行冒烟。一级14:10授权E一次apply已调用，结果正在返回。OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-gap-e-root-ztu81lix；remote=/home/ubuntu/base/c112/observer/incoming/observer-gap-e-root-ztu81lix。
- E监视必须startup就绪后完整600s/21个真实head样本；lag<150且不升、429<=1%且分母>=30、paused dispatch0，失败精确停止ownPID/保全部gap/state，无自动重试。此时尚非10min PASS。

E实际结果：209868/209869已14:48:09Z停止，原因heartbeat_stale_or_not_fresh，HB age本身新但head_read_age57.754s/data_fresh=false；仅样本1(真实lag40)，startup100.01s，未满600s。cursor52599883→52599934推进51块，gaps8(只新增E[52598483,52599883)1400块)，59付费请求=call52/head3/log4、4290/4080、1180CU=$0.000354。STOP证据watch-failure正常保存；S0两PID活，无自动重试。lite新d713/e8已一级14:49代码ACCEPT/11测97.135s，独立仍运行。

14:52一级裁决：新机observer今天不再重启；E实际不是吞吐验收，因head只读3次/57.754秒旧触fresh闸。离线head节奏/阈值/CU/producer反例一页后置lite，U26D不动。d713/e8一级14:49 ACCEPT，原文严绑e8，独立→真dry→原文。新20pins实际manifest a6843ac6/零RPC核87余213、work空、gas未建。
