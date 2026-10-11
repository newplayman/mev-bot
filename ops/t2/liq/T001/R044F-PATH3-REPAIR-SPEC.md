unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级codex gpt-6-luna medium，直接在Mac本worktree离线开发，不得MCP/Gemini/agy/子agent/再委派。Codex额度错误停。限40min，R044最高优先，第二并发槽。
R044F路径③新任务：只做离线客户端/配置/100请求冒烟运行包准备；根验收后自行在Ohio发授权100只读请求。你不SSH、不访问家庭节点、不得自行启动影子或RPC；所有真实网络由二级验收后跑。
依据一级INBOX04:40Z/本轮user：Ohio tailnet已打通家庭节点http://100.107.67.17:8547，chainId0x1237=4663，单往返约0.52s；节点追块，追平eth_syncing=false前绝不能在线shadow。原d343 Linuxbinary沿用，不编译、不改engine。任务不是旧Darwin回放返修，来源与paramtape缺证留存，不虚构已回放一致。
硬线不触碰钱包/私钥/secret/env/~/rh/nodes/18.191.158.48/家庭LANrouter/iptables/systemd/cron/生产，不交易签名、无RH_LIVE_ARMED/LIVE_STOP改动，不下载安装删除reset/forcepush/他人分支。Mac无网络（fake transport测试即可）；不付费不key3。仅本题files外置tmp。
1 写可部署到Ohio研究目录的Python stdlib只读JSONRPC batch客户端，允许chainId/syncing/blockNumber/eth_call/getLogs/getBlockByNumber等只读小allowlist，拒绝send/sign/account/unknownmethod。固定endpoint只允许上面家庭节点Tailscale URL，不开其他地址。默认batch<=50、并发<=8且配置非法拒绝。no retries；429/timeout/网络异常/响应缺id、重复id、wrongid等UNKNOWN fail-closed；JSON-RPC错误完整ledger，未知完整性停，不假成功。
2 单次冒烟硬预算100 JSONRPC元素（不是100HTTP批次），所有metadata探针都计入：chainId+eth_syncing+blockNumber共3个顺序请求；chain错误停。追块仍允许此小吞吐读测，但不能称head-state-ready；余97用固定冻结watchlist选择小规模可读状态：V2 getReserves()/V3 slot0() 与几个<=10块getLogs，block锚定元数据取到的家庭head，不碰未来链头；调用原selector可本地有来源，输出raw结果含error。无secret/任何钱包调用，不使用Alchemy对照（当前100只家庭源）。设计7个<=16请求batch并发最多7以观察加速，配置可<=8；只有根显式执行--execute-smoke才发网络，无import/plan自动网络。
3 budget持久计数/独立新run目录/锁，HTTP前reserve元素，失败已用也算，退出后同目录重跑拒绝、不能重新填100。ledger每元素id/method/params/source/批次/monotonicns开始结束/HTTP/error/result长度或raw文件SHA；逐批响应raw落盘。报告真实总元素/HTTPbatch/峰值并发、p50/p99 RTT、wall/成功错误、elements/s、batchvs单探针仅不同method/样本小注明不可纯延迟比较，100抽样不是全bootstrap完成。UNKNOWN停与requestcap证据可测试。
4 离线fake production端到端fixture：正常100/预飞计入3/批次乱序id可正确配对；101预算拦截/重复run不重试；missing/duplicate/wrong responseid或429/timeout停；batch51/concurrency9/endpoint与method越界拒绝。测试真实client->ledger/output，不是返回constant helper。
5 更新R044F路径③规格/未启动配置模板：在Ohio跑SHA d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3的原Linuxbinary，冻结watchlist/inputpin原值；家庭源bootstrap/getLogs都记ledger；追平前无engine启动命令执行。run_config不能含key。未来放行另需eth_syncing=false+附近状态可查、链进度/coverage/bootstrap时长。性能结论只状态完整性修复命中率，Ohio家庭0.5s非实盘延迟。计划Alchemy对照如用必须另gateledger且<=10block，当前不要发请求。
6 交tools/r044f_family_batch_client.py/tests/test_r044f_family_batch_client.py、ops/t2/liq/T001/R044F-PATH3-PLAN.md、ops/t2/liq/REPORT-R044F-PATH3-PREP.md<=25、out/r044f/path3 package命令/非密配置/plan/fixedinputmanifest/code-test-outputSHA/实际离线测试stdout。指定根SSH部署到/home/ubuntu/ohio_research/r044-shadow/新目录的方法，只写不执行。本地冻结source路径/sha可读取先前F/frozenpack。没有家庭probe结果不得声称100通过；状态PREPARED_NOT_RUN。
只commit本题明确文件，40minfreeze，guard通知root；无运行长后台，无自动循环等节点，无第三层派发。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根首验f2c9eeef 4 passed(0.03s)，未部署未网络。一次同medium原预算小返修，deadline仍05:19:45Z。以下阻断必须修，不能只是报告解释：
B1 execute() transport=None就PREPARED_NOT_RUN即使实际self.http发完100；应该按实际计数/错误判PASS或UNKNOWN_STOP，plan-only才NOT_RUN。CLI错误exit非0；真实HTTP路径用monkeypatch Client.http fake fixture验证100成功不是NOTRUN，无实际network。
B2 JSONRPC error先写成功ledger又except再写UNKNOWN，实测1请求2ledger行，必须每reserved元素只有1最终记录，error原文保留。成功部分累计要依据ledger逐元素，不要3metadata成功却success0；HTTPattempt含timeout要计。
B3 response有id但没有result/error当前当成功。要求jsonrpc2.0、result/error恰一，合法type；错误/缺字段UNKNOWN stop。batch()自身也要核method/params，不能绕cfg。
B4 并发遇UNKNOWN的停止旗标须在新batch reserve/发网络前检查，executor队列取消；inflight可收尾照实ledger，禁止异常后新发/重试；fixture concurrency=1 firsttail fail，后6tail无HTTP发出。
B5 冻结watchlist实际有is_v3/is_v4/venue，原“没有协议分类”错误：仅20byte地址且is_v4 false，按is_v3 true选slot0/false选getReserves，记录pool元数据与sourceSHA；绝不能交替selector凭guess。RPC eth_call返回空0x/短length不可算状态可查成功，按getReserves3word、slot0至少7word候选结构check，正例fake必须真实长度，实际采样分类若原状态类型仍UNKNOWN就不采用。
B6 metadata chainId应第1请求后马上核，错链即停1，不再2/3；syncing true/object允许吞吐但head_state_ready false；固定headstate返回有效才ready，100样本不bootstrap。响应raw与ledger每id唯一；重跑runDir拒绝/预算100不可超，batch<=50并发<=8。
部署命令只写不执行；Mac仍离线无SSH/家庭请求；修真实production fake输出与manifest/report/config，修完commit本题退出，由根验收后执行一次Ohio100。
