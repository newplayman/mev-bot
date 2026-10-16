[ESCALATE] T308 Base晨间一份合并原文草案，供一级逐SHA审；不交用户、不执行。

按一级最新纠正：由c2-gen起草，一级审后交本人在t2-c112贴。撤销T307“不接收/不代起草”的口径；c2不代本人批准。格式参照c2-liq T273的基线→窄修→同SHA自闸→CLI→全部限额/收尾。

具体范围：拟建t2 unsigned provider+单测，sender仅必要共享只读构造/上下文导出≤40行业务，原sign/send/nonce/账不动；gen loop显式factory接线≤35行业务由gen另经一级确认后写。拟建provider80–150行；t2消费者/continuous/paid模块/s0_pipeline保持原字节。代码当前尚未实现，不虚构final SHA。

T306(50193)实际383.45s退出，交11事实/范围/草案；只部分接受来源。root已核callable三参、main未注入、None必UNKNOWN、现calldata_for/calculate_min_profit确实存在、Sender.cache实例内存确有nonce/base_fee等。纠正其两点：provider直接输入为六个变量字段，不是强制七字段chain_id；compact哈希九键含固定chain8453/value0/type2。独立S0进程不能直接借Sender实例cache，草案把上下文可核取值/生命周期列必需实现，非已有闭环。其“scale待确认”已被T307一级裁定取代。

当前通过：fix4离线B120与root5、20UNKNOWN/30拒；新portable20源/287raw/7imports/30历史；scale重复标记语义。未通过：provider/CLI注入、t2同一最终整包/资格、当前独立fresh source与epoch/同B全证、真实S0签名引用、物理source-audit闭合、新机同CLI全路径及预算trace。19多feed仍UNKNOWN、11单feed不等准入。本草稿所有技术缺口都列为前置，任何未知均不启动。

请一级重点审三点新增范围：①provider+gen注入精确文件/行界；②一次真实只读验证窗总24次(free+paid合计)/30min、最多480CU/$0.000144，属于本草稿新增申请且仍待trace≤24，不沿用已消费窗口/不reset R5；若一级不接受该数值，改稿再封SHA，不擅跑；③全部自闸后仅一个隔离record-only影子≤30min、与预飞共用总24帽，保原pipeline3696337/continuous停/observer停；不授权旧S0换版或任何签名。这样保护“LIVE仍off”，也不把未补连续签名引用当已具LIVE资格。

同CLI不是已齐：最终readonly/record-only精确argv及输入SHA须修后落COMMANDS.json，唯模式/新唯一out允许差，一级逐SHA终审，不用占位命令或旧CLI假称PASS。新角色0钱包key/签发，所有现S1资金帽原样列明但不构成发送许可。原publicnode ban至2100/旧continuous4xx缺证仍闭、不重连；若需恢复观察源/旧pipeline切换/真实shadow签名，须后续另列范围，不藏进本段。

基线23源逐个git show实字节核同。草稿自核、完整SHA与时间见MANIFEST.json/SELF-CHECK.json。早期USER-PASTE-DRAFT/SOURCE-MANIFEST仅编辑底稿保留；一级审阅唯一入口=USER-PASTE.txt及MANIFEST.json，不用底稿hash。无新RPC/paid/key/生产动作。
