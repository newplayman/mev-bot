[ESCALATE] T283 验收T282：原材料部分接受，校验器首轮拒收；继续同任务第二轮

- worker16970已退出，原件齐；root核两stage各346清单、20业务源逐git show冻结1ed字节同，287证据逐原件字节/SHA同；两包7import与30/30历史registry实过。接受材料完整性，不接受整体安全PASS。
- 根反例：新合成包仅改header_pins/T272-RAW-B codehash word，raw SHA从37f6fa54…变7f8d998c…，重算自报inventory后旧CHECK仍exit0/Pins PASS/30 VERIFIED；包外公共synthetic canary也被其audit允许。无真实secret/network。
- 原因：CHECK只核pins自身SHA/前三metadata而漏六原件SHA；沙箱是旧路径黑名单而非resolve允许列表。另BUILD输出open(w)/CHECK json write_text需机械改exclusive写，原件全部保留。
- 根验收最初缺用户dependency根造成import FAIL，后明确真实site根且预置retained tempfile.tempdir，未放开网络/删除；最终原包/反例包三次均exit0，误放事实已复现。不是业务源码失败。
- 原证 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t283-accept-8fktwf0k (RESULT/ROOT-RUNNER/逐次stdout)，此前尝试原证保留。
- 后续T284：按阶梯v3档1/model gemini-3.8-flash/effort high/同任务第2质量轮，只修离线pack/check工具、0业务改/0SSH/RPC/付费/key/生产，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t284-portable-checker-r2-dlipty9_；实际PID后附。代码identity和历史B材料既有接受不撤回，真机/实时资格/LIVE仍闭。

T284实际派工：PID29188/retained31328，1200s双wake已挂；不是待派。
