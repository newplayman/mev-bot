[DONE] R044按一级16:49Z裁决启动3rps单次新目录冒烟；尚未判PASS，本版不含hook模型。
旧run-20261010T164422Z已FAIL收尾：wall16.961s、有效engine采样0.3144s、decisions0、gate记录147请求/1次429。
429 marker明确HTTP_429_TOO_MANY_REQUESTS，gate锁存且监督停机；旧controller/guard已退出、18600/18601释放，未进入2h。
旧全方法汇总latency p50=76.003ms、p99=895.011ms；此为gate整体统计，未冒充仅eth_call分位数。
一级明确批准429后降速新run重试一次；无未授权自动重试、换端点或加key；旧证据完整保留。
新run=/home/ubuntu/ohio_research/r044-shadow/run-20261010T165125Z；原pack/bin/vendor/B最小包复制到新目录，原包不改。
新binary仍d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3，Ohio再核一致，无源码/引擎发送逻辑改动。
gate所有上游调用含bootstrap/bridge/http统一≤3rps；bridge每轮sleep从0.5s改3.0s，WS push不计RPC，不用真实feed。
根本地限流抽验：4次acquire耗1.005s、rolling_peak3；Ohio新版两个runner和bridge SHA与本地逐一核平，shell语法通过。
冒烟target900s、PASS有效≥850s不变；降速bootstrap另留最多900s，总engine/外层墙钟1800s，超过即停止并报失败。
禁自动缩表重跑：本轮仅level0/一次获批尝试；CPU持续3个10s>80%就停，不追加尝试。
正式阶段若获PASS：bootstrap同留900s，目标7200s不变，总墙钟8100s有界；启动前必须先notify一级。
根controller47226、独立guard47227，16:52:38Z实际启动SMOKE_RUNNING；监督脚本/退出/日志外置保存，非模型常驻。
再次429/quota立即锁存停；任何smoke非0、缺真实engine日志、peak>3或原PASS标准未达，都停止且notify、不起2h。
PASS仅涵盖非hook池：本版未接hook模型，hooked152池跳过；旧tax约69.54h按UNKNOWN，不能宣称当前税或收益证实。
B d070最小包已接受但研究数据/利润/命中率PENDING；本轮无钱包、私钥、签名或发送，未触碰实盘服务。
证据T001/R044-3RPS-RETRY-START-EVIDENCE.json、R044-3RPS-RETRY-OVERRIDE.patch、R044-ROOT-3RPS-CONTROLLER.py。
TASKS/状态板已追加，完成/异常自动notify，派完结束本轮，不用模型轮询等待900s。
