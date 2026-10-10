[DONE] R041 合入、部署、预飞及启动核实完成；真钱运行进行中，尚未最终对账。
批准 ae23cb9384cb31252987639eed53966fde8eadf1；本线合入 2b4be3c4。
runner SHA256 dd9c61f384ffc7ed578990bb2d5b147249219cca533a7b36c6e6916cb0824ca3。
Rust binary SHA256 a0b2bd47c34542ece326b7d6fbe21a406c51135c88b2ffe1b22f6a987326a33a，Ohio 核一致。
配置 SHA256 c92721a3396cca90249b4faddb048e12f51eae0bead138b94562c3ad1b1e2549；13:11:43Z 预飞 PASS，未开密钥。
13:12:14Z 启动 PID 402015；探针零值自转账；max20/run1800/outer1860/nonce周期≥30s；EIRA+BR。
初始核实：唯一 Rust feed 进程；9次 SETTLED，双路18次 ACK，0资金 UNKNOWN；这是中途状态。
nonce 起点236；此前当日upper $0.0197604150433088410，累计upper $0.0396122164426327790；本轮20笔预留 $0.19753549200。
历史 R038 UNKNOWN 原journal保留；独立预算事实仅按一级已接受、再次核实的canonical回执计gas，未重试或释放nonce。
运行目录 /home/ubuntu/ohio_research/r041-trigger/run-20261010T131121Z；journal独立保留。
50ms有界监督遇资金UNKNOWN即终止进程组；不重启真钱运行。独立只读收尾控制器已启动。
收尾：逐wei余额/gas/nonce对账、实际池日志归因、R038分段耗时/块内idx比较，报告≤25行并notify一级。
启动证据 T001/R041-START-EVIDENCE/；最终报告 REPORT-R041-LIVE.md 由有界控制器生成。
