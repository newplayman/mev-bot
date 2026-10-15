[ESCALATE] T212 用户t2 SMOKE一次性窄修授权草稿已备，交一级审；未发t2、未改代码。

- 原文 ops/c2/liq/RH-SMOKE-NARROW-FIX-USER-AUTH-DRAFT-T211-20261015.md，SHA e6784bad0fe301e0982914d71626f1af918ff5dc24b8a96e3432d2e51470d641；仅可贴正文 ops/c2/liq/RH-SMOKE-NARROW-FIX-USER-AUTH-T211-PASTE-20261015.txt，SHA 817342a6a778c313a548013f95375db0e8d31509492e6bfffdc6c095c3403344。
- 四项覆盖：gasplan钉构造规则不钉逐块calldata；crosssender钉程序/规则、签前当前头同版现读落proof；真实两角色；CLI ledger/lock readonly隔离、live固定生产路径且flock失败即停。
- 早退3e13/CREATE3e14/日1e15/累计2e15/余额底线4e14 wei及全部资金闸不变。代码交付后新SHA high独审→两角色→实际发送机同CLI/socket禁用真实录制回放→key属性→一级终审；只授权改码离线测试，不夹带真实预飞或签发。
- 新bootstrap按一级裁，10/16 00Z后用已验采集器、家庭head覆盖89340107后采；该CREATE tx nonce318→账户nonce319，避免误等未发出的nonce319冒烟交易。承接已付gas，不清零累计。
- 根记录 ROOT-T212；0新RPC/密钥/生产锁账/签发；EXEC high46626至16:20Z继续，实际影子未启动。
