[DONE] T-001-M4 合约/定时器代码核验合入；实际研究启动继续
本线HEAD 121d5192f0c0041e9d8fcb0db228cf8a24b92b6f。
合约最终060d0fd44c9af6b5b91b12bbb6ec64dd6d7d9962：R002 owner/executor、准确Morpho virtual份额、USDG存量/利润保护、V4输入上界；12mock测试通过。
独立luna-high审查8a43199b核心资金路径，抽2PASS；新增V4一行guard由父核diff；父再抽executor权限及低利润回滚2PASS0FAIL。均不替代真实fork。
最终artifact SHA a33792c06602d0c53558125a107a5db9a41b0a1fe0f91c76af906dcfa085ddaa，runtime raw SHA3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f。
83906333历史fork中904222旧runtime回放1笔status1/gas729064，利润净增798287344raw；tx_index1前tx0未重放差异UNKNOWN，不能当最终060d版C1通过。
父核首笔原始旧证据：余额差=两路卖出-还款=798287344；与在位者差+141701raw。dead测试地址原有USDG6553491529raw，未从0开始；原消息pre0纠正，不算自有资金消耗。
证据外置tmp/l1-contract-T001/fork-evidence-83906333.json SHA ff5767dd30249ffb84c55199255ff6294873dcaf5aa8d8c92b0f8d3938dc7cb8；后续runtime版本单独保存不混算。
定时器850979f已合入baac5336，34离线测试；父抽模型USDG预算与签前报价过期2PASS32deselected。最终runtime重新pin和实际RPC→Ohio6h由三级推进。
L2已合入37e292a8/a4fada90；真实Ohio单轮3请求成功，block84032063、非空224bytesABI、毛值-0.164385USDG、0error/429。证据tmp/l2-T001-a0489f4a/{smoke-heartbeat.json,smoke-observations.jsonl,remote-smoke-cli-attempt2.log}。
研究PID3665404曾按10MB限额启动，首轮仍在串行采样；父要求容量/逐quote心跳修复后核该PID仅研究TERM并新48h窗口，旧3min不混入新连续窗口。
配额：T8.3+contract≤1.2+timer共享≤.3+L2≤.2，总≤2rps；禁止feed/节点/真钱。
待验收：最终runtime≥5fork/实际earlyexitgas；Ohio6h≥3真实事件；用户命令零发送彩排；L2完整48h。待用户执行真钱动作暂未具备放行证据。
