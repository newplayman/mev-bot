# SMOKE readonly完整输入装配必核（T1J14:40修订）

- SOURCE manifest逐成员核SHA，双角色/真实git闭包/冻结信任根齐；gas、asset、deploy、cross和qualification五输入与18键绑定。
- **cross-sender的source_files必须逐项核：相对路径安全、存在且普通文件、SHA逐字相符。源清单声明的每份原件都是必备输入，不能只复制cross-sender-ledger.json。** 调用只读助手：`python3 -B ops/c2/liq/bin/check-readonly-input-dependencies.py <stage>/inputs/cross-sender-ledger.json`；非0即禁止称包就绪，不执行readonly。
- 本轮必备 `inputs/create-closeout-archive.json` SHA `bc60e8e4396d4e5ec2c0f7c1ff7acd2c87efd5c4c667c57c9b2fe51c36f451ee`。该文件列进部署附加输入inventory并实盘复核，不改410候选源清单、不改cross文件字节。
- 当日proof原件及原程序SHA/日界、永久ledger证据依赖均齐。只读副本与生产同轮SHA一致，nonce变化停止；proof不用于掩盖未知或重置累计。
- 所有部署写只准新唯一文件，以xb/O_EXCL创建，目录新建exist_ok=False；不执行T492的wb/w安装器。已存在旧包/旧输出不删不覆写。
- 每次readonly用新唯一out，事先不创建。readonly/live仅mode/out/ledger/lock恰四差，五输入SHA同；批准一次readonly argv不授权live。
- 失败原件留存，实际rc/JSON状态/动作标志必须有原命令证据。key只stat，无内容读；全路径和key metadata交一级逐SHA终审，终审前0签发。
