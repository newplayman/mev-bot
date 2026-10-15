# T256-R2 新机只读窗口具体上界（cf73eb9bc，待T258过闸）

来源：一级fix2移交新增3个实证项：dRPC EIP-1898 blockHash支持、真实profile加载、单次RTT<=0.405s。承T256，不改变生产启动/付费试跑/LIVE边界。零钱包key；现有RPC URL只经冻结helper文件引用，不打印/复制。

- 冻结项：cf73eb9bc完整SHA+最终13文件白名单（s0_pipeline仅选择客户端点）与四fee模块原SHA；T258非作者第2轮实审过后才物理验证。源码/路径/账本anchor/proof/停止状态/共享额度不符立即拒。先0RPC独立stage全路径加载和client classify：public+paid标签拒、未知对象拒、profile缺坏/错proof拒；实际PaidRouterRpc只由build_paid_rpc校验生成。
- 原证补齐子窗口（历史B52654112，不冒称当前新鲜）：49唯一非零合同eth_getCode各1，独立来源eth_getBlockByNumber(B,false)各1共2，chainId1，当前head/header2。公共实际计划54次、总硬帽60次/10min，失败也占次数，403/429首次即停不重试不换端点。仅guard已有免费HTTP端点，整机共享2400/h/<=1rps；发出间隔设>=1.10s并记录实际单调边界。无API必要项，Morpho API0次。物理开始前只读确认小时余量>=60；不够等自然释放，不绕闸。
- 付费transport资格子窗口：既有profile真实load/identity/proof/anchor先0RPC验证；随后对已有30市场中的price()使用从独立header核得的B hash，参数{blockHash:hash,requireCanonical:true}，实际eth_call至多3次 + 错误/异常保留余量1次，总硬帽4 paid attempt/80CU/$0.000024（按现20CU/次），不自动重试403/429/参数拒绝；既有日1.9M/$.57/累计$7报$8停/共享暂停/账坏disabled全保。该预算单列，不挪用T254/R5或旧observer试跑额度。
- 付费测试必须保存原始请求体中blockHash对象/真实返回字节与SHA，比对已有相同B price；要求3次有效读均一致，不把数字block参数fallback称EIP-1898通过。方法白名单仍只有已有eth_call；不加paid getCode/header。记录每次socket边界发出时间、单次网络RTT、含limiter等待的router总耗时，两者分别报告；RTT逐次<=0.405s，用最差一次判、不挑最小值，缺测/超界不宣称可达。串行设>=1.10s，真实生产1.4rps时序另由R6固定假时钟核，不放宽6s。
- 全路径与口径：上述补证只补registry点状身份/transport资格，不能凭原B历史数据造当前HF/observer新鲜；代码epoch仅[B,B]，原gap真实保留。实际observer生产仍停，付费生产/observer子进程stub并标出；完整实盘sender只读预飞由t2按本人范围自行跑，不能把stage stub成功冒称真钱全链PASS。
- 输出：唯一stage目录与manifest、实际命令、方法/数目/费用、逐请求日志、B/H/S/C/N/3块/6s/30s各闸及UNKNOWN理由、sign/send/wallet_key_read0、原PID/cache/offset/pending/STOP前后不变。无SKIP/UNKNOWN总PASS。验收后交一级终审登记，不自动生产重启。

本R2把上界收敛为60公共+4付费(80CU/$0.000024)、API0；T258 ACCEPT后仍须一级确认此具体窗口预算/命令与运行边界再开，不在本报告发请求。
