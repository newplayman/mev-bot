unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R044 Alchemy恢复：新有边界离线任务，agy gemini-3.8-flash-medium 第一档一次，限40min。你只开发与fake测试，不SSH、不读取任何env/key、不连真实RPC、不启动900s/2h；根验收后部署运行。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-alchemy，base e56fd4ee/A代码9c89292f。只改tools/r044*和本树ops/t2/liq/T001/R044-ALCHEMY*交付文件；不修改其他树。无私钥、交易、live、生产服务、节点配置、删除、reset；临时文件仅外置盘。
已授权状态源：Ohio /home/ubuntu/ohio_research/r044-shadow/secrets/alchemy_rh.env 0600，部署shell只能set -a; . 指定文件；含RPC_RH_ALCHEMY_HTTP/WSS，不得打印、复制、日志或命令行展示URL/key。gate必须从env读取上游（例如--upstream-env RPC_RH_ALCHEMY_HTTP），禁止展开URL作为CLI argv，异常/日志/metrics脱敏，上游身份只记ALCHEMY_RH。不接触真实文件；fake env含明显secret用反例验证stdout/stderr/files不泄露。
一级17:20Z覆盖旧规格：RH chain4663，所有HTTP/bridge/batch元素共享rolling<=12rps；每次冒烟总upstream请求硬上限12000，正式100000，所有bootstrap/bridge/验证计入，超限锁存并停，429/quota即停，无自动重试/轮换/付费。atomic计数预留，批量按元素计数，失败请求算数，超限不得发出，计数落盘且同phase重启不归零。B事后采集预算须纳入正式总账或停下等待根，不另开无上限渠道。
复用HTTP轮询→localWS bridge即可，不必新WSS；gate cap覆盖全部。修改smoke/2h runners，正式绑定PASS输入SHA。现成二进制SHA d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3，不改engine。部署root override参考只读 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/runtime-20261010T165125Z/tools：修两个bare boolean flags。修上轮根配置缺口：800ms客户端默认timeout、4workers/16bootstrap并发在低预算排队大量超时，研究engine已有CLI参数设置合理timeout/并发；仅现有支持参数，不编造。bridge轮询需跟上约2.5块/s，所有请求仍共享12rps，不跳过中间块/不以推送次数冒充processed。sampler覆盖整个engine生命周期每10s含bootstrap，完整shutdown/summary不竞态；连续3次CPU>80%停并报告，禁止自动多轮超限。
冒烟新run900s有效观测（bootstrap另算有界<=900s，总outer1800+kill10），正式7200s有效观测outer8100+kill10。不吞退出码，原所有闸门保留。新增coverage>=95%：同一有效观测窗口链上start/end块号形成分母；从engine实际处理的去重块号计分子（不是bridge headers重复backfill/push次数），完整证据无分母/缺时间/差数即UNKNOWN failclosed。合理同窗口边界，不得把bootstrap期间链上增长计进900s分母。bootstrap成功率记录真实ok/(ok+failed)及n、initialized windows，没有成功/状态不完整仍FAIL；一级没有指定成功率阈值，不要虚构一级要求。必要coverage证据来自已有gate/bridge/engine字段或日志，无需改Rust。不能证明实际处理块则明确BLOCKED，不降低标准。
Fake测试：cap并发/batch准确、cap+1无上游、429锁存、secret不泄露、95%通过94%拒绝/零分母UNKNOWN、bootstrap失败拒绝、旧1s/exit1/blocks0拒绝、完整采样。实际执行测试保存原输出。本版无hook模型，旧tax UNKNOWN不声称准确率或净利。
交付：独立commit+diff，工具/配置SHA，≤25行报告，实际测试输出，部署命令模板/运行包（不含密钥）和root控制器模板（先PASS notify一级后2h，失败notify stop，不自己跑）；引用既有vendor/binary/inputs无需复制大包。根会复算判据，不接受自判字样代替数据。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
