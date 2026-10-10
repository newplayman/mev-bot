[DONE] R033 luna medium 20min预签缓存修改已派
实际派发2026-10-10 01:01:06Z（一级标题01:05Z）；硬截止约01:20Z。
执行器/root/r033_presign，gpt-6-luna medium；独立树wt-liq-r033-presign，branch liq/r033-presign，基线729a764f/代码1fa6206e。
R032一级已接受；根抽测main fake全路径与同帧缓存2PASS，独立树clean；当前阻断为触发后estimateGas+签名。
目标：等待前完成预估gas+margin+预签下一nonce，缓存raw/hash；匹配→SEND_START零辅助RPC/零key加载/零签名。
用户最新R033允许触发前预签，覆盖旧无触发不签名测试要求；无broadcast终态仍NOT_SENT_DISCARDED不锁nonce。
60s过期或fee近cap维护期刷新；旧未发缓存discard同nonce不递增；超过cap停，不提高已批费用上限。
维护deadline需避免provider将短timeout误作重连；过期触发不得在热路径重签后发送。
timing三段recv→match、match→send_start、send_start→ack，准备耗时另列；fake E2E记录调用顺序证明热路径无读RPC与签名。
交完整增量diff、freeze/clean、SHA、tests原stdout、短报告，交一级审；不合根不执行新候选。
审过后立即自主预飞→max_triggers5/run_timeout<=900冒烟→对账→notify；需唯一feed/独立journal/完整费用carry-in/当次SHA。
本轮全fake，未读取密钥、未真实feed/RPC/签名广播；规格T001/R033-PRESIGN-SPEC.md，结果待三级交付。
