[DONE] T-001 BR公开协议补核；未读取token或发送交易
T8报告§7已有一级Ohio认证/free1Tx每5s的证据描述，本次只补核公开官方接口，不据此冒充agent现场认证。
Ohio endpoint `https://us.robinhood.blockrazor.io`，来源：[RH endpoints](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/endpoint)。
方法eth_sendRawTransaction、params为一个signedraw字符串、Authorization Bearer header，来源：[RH API](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/eth_sendrawtransaction)。
免费新用户1Tx/5s，来源：[RH pricing/limits](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain)。不将普通RPC的5rps当此发送配额。
health为同授权的/health POST空body，来源：[RH health](https://docs.blockrazor.io/transaction-submission/transaction-sending/robinhood-chain/health-check)。本线未调用带token的health或发送接口。
已指示C3作者做默认disabled适配+fake协议/全局5s配额/429指数冷却/不盲重发测试；token只未来用户runtime ENV/file引用，不在命令或日志打印，不使用feed/WS。
真实endpoint/account能力需要未来用户/一级可信证据；当前公开文档核验不代表C3放行。完整CLI/零发送三条彩排及C2仍在做。
