unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级codex gpt-6-luna medium，40min，直接Mac本树，不MCP/Gemini/agy/子agent/再委派；Codexquota停。R045常设下一项；R044G同时高优先并发总<=2，04:10用户确认luna。
R045t：S的真实top20未列topic局部语义筛查。理由S合d493aaa3盘点32763未知log/2377组，不能把“未知”自动当新套利；需查是否仅已有协议未进有限catalogue（手续费收集/创建/结算）或确实缺ABI的样本，把后续精力转向有数对象，而不是再次虚构零样本签名。不是复审S，也不复审A-R。
硬线纯离线0网络/browse/RPC/SSH/feed/env/secret/key3/钱包/节点/生产/交易/签名/家庭路由，不download/install/delete/reset/forcepush/他人branch。只本题files外置tmp，不改S或engine。
1 输入冻结本树out/r045s/data/top20.json/groups/summary/raw3/S根manifest及P3双cache/registry固定SHA。Top20是20个(emitter,topic)，可能重复topic，多emitter不得合协议。用已有Solidity event、ABI JSON、本地研究签名目录按runtimekeccak尝试匹配。限定仓库已有文件，rg排除secrets/*.env/rpc_raw/target、不看providerURL。来源每条path/line/SHA及签名规范tuple rules；没有localABI则NO_LOCAL_SIGNATURE_MATCH，不凭topic在脑中记忆命名协议。
2 拆匹配等级：LOCAL_SIGNATURE_ONLY/LOCAL_ABI_LAYOUT_MATCH/CANDIDATE_SOURCE_BINDING/PRIMARY_UNKNOWN/NO_MATCH；signaturehash相同不能证明emitter实现协议。indexed flags/ABI不在字符串时UNKNOWN，不猜decode；多个来源samehash不同indexed布局保存AMBIGUOUS_LAYOUT，不挑喜欢的。若可信本地ABI/source足以decode，则ABI严格word/sign/padding/dynamicbounds校验，badlog/malformed排除，有限候选shape解码，不强称官方部署。
3 Top20逐组记录S事件数/独立tx/观察块、匹配签名/来源、decodedshape数、未decoded数、是否与已列swap同tx共现（严格receipt join/sourcepayload，Sparser仅只读复用），raw的字段语义只如ABI允许。手续费/mint/contractinternalevent仅标签候选，没有完整余额/netgas/prices/trace可经济UNKNOWN；不把事件当新策略/盈利/intent证明。
4 至少3不同实际top组 raw匹配或未匹配样本，完整receiptidentity/topics/data+source行SHA/已证ABI解释或缺证；可作positive mapping代码fixture但必须合成明确标，真实数据无match时报告NO_LOCAL_SIGNATURE_MATCH。生产从固定top20+cache+localABI->CSV/JSON路径fixture：成功本地layout正例3组、多个layout冲突、badsourceSHA、wrongtx/bhash/logidx/getLogs错payload、malformedABI/dynamicpadding/zeroDEGENERATE、未知topic不得猜名。
5 统计“能够匹配签名”的覆盖按事件与独立tx分别，tx跨组去重，不能20组tx数求和当唯一tx；source binding/primary份额不明UNKNOWN，n<3组按观察DEGENERATE。真实全量top20扫描并code/tests/ABI/source/input/output SHA/commandstdout。最多3个后续建议按实际缺证/样本，不自做网络或资金动作。
交tools/r045t_unknown_topic_semantics.py、tests/test_r045t_unknown_topic_semantics.py、ops/t2/liq/REPORT-R045t.md<=30、out/r045t/data逐组CSV/summary/raw3/catalogue+sourceSHA/命令stdout/缺证。仅明确本题filescommit，到40min冻结guard通知root，不再派发/notify一级。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根首验d964eb25，13 passed(0.04s)，未合。一次原luna medium原预算小返修，deadline仍05:39:17Z；agy恢复不重派进行中任务，不升级。必须实际修下列阻断：
1 当前run里decoded_shape_count恒0，即使匹配可信localABI也不调用abi_decode；test_fixed_pipeline...仅手写CSV/JSON模仿产物，非生产入口。需要配置化source_root/S-input/cache/registry（或同等隔离fixture参数），production run从固定top20/cache/localABI真正生成artifact。三组成功layout fixture应实际decoded>=3，signature-only/ambiguous/NO_MATCH不得猜layout。真资料没有ABI可仍0，测试synthetic明确。
2 同一个生产入口fixture覆盖3组未知topic/合法layout/AMBIGUOUS_LAYOUT、坏sourceSHA输入pin真拒绝而非assert sha不等、receipt错tx/bhash/logidx、getLogs不能补、成功与failed或unknown同tx矛盾整tx隔离（same_tx_swap_counts先过滤failed再比较variants会漏冲突）。不得把被隔离交易继续算JOINED或decode/coverage。
3 当前abi_decode动态offset下界用32*len(types)而不是nonindexed head数量，有indexed address+nonindexed string合法offset32被误拒；加正确生产fixture/strict坏padding及动态bound反例，必要最小修decoder。只承诺支持已测types，复杂tuple等缺证UNKNOWN。
4 保持真实local source签名引用/本地shape与官方deployedidentity分级；真实匹配Exchange一组872events只是签名；正例不得写成真实部署/收益。Source SHA索引不能与运行后代码变动不对应，最终重跑固定真实top20+SHA。
5 原worker读T2_NAME违规已披露，公共role变量非secret不扩大权限，本轮不得读取任何env或引用父ROLE；仅按这份三级spec。本任务主要worker不要再自己扮二级。
仅本题文件code/test/report/out重跑；不得更改S/parser/engine，无网络/RPC/新派/第三轮，完成明确commit退出guard。
