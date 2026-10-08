# T017 只读 feed 监控

`monitor.py` 仅在 root 明确执行时采集：主 feed TLS WebSocket、节点本机 `127.0.0.1:8548` 的 `newHeads` 订阅，以及 `127.0.0.1:6070/debug/metrics/prometheus`。脚本不写节点文件、不触发交易、不读取消息体以外字段；stdout 是唯一采集输出，root 应从 Mac 端保存。Feed 记录仅保留 sequence、合法 `blockHash` 和接收时 monotonic 时间；head 记录 block、hash、parentHash、wall timestamp 与接收时 monotonic 时间。指标只保留 `arb_feed_*` 数值，source label 使用进程内 `SOURCE_n` 序号别名，不保存原值。

监控仅建立到配置的官方主 feed 和本机 RPC 的连接，不能证明引擎实际使用哪条来源。当前 root 提供的现场证据为主 feed 列表有 `OFFICIAL_PRIMARY`、`OFFICIAL_DELAYED` 且无 secondary；指标 `connected`、`disconnected` 无 source label，`disconnected` 是 Gauge。监控采到的 source label 缺失会如实计数；若出现 source label，原值只用于进程内查表，输出为 `SOURCE_1`、`SOURCE_2` 序号别名。不要把连接时间相关性描述成引擎选源证据。

## Mac 发起的短采样

在 Mac 的安全外置盘目录执行；将 `NODE` 换成已配置的 SSH 主机别名，将输出路径换成外置盘上的本次采集路径。命令以本地 `tee` 落盘，node stdout 不写文件：

```sh
set -o pipefail
ssh -T NODE 'nice -n 19 python3 -u - --duration 120' < tools/t017/monitor.py | tee /Volumes/EXTERNAL/T017-short.jsonl
```

短采样使用的 `monitor.py` 版本应与分析代码版本一致。运行前可先在 Mac 执行本目录的 mock 测试；此处不要求 SSH 节点做代码测试。

## 第三轮最多七小时

```sh
set -o pipefail
ssh -T NODE 'nice -n 19 python3 -u - --continuous' < tools/t017/monitor.py | tee /Volumes/EXTERNAL/T017-window.jsonl
```

`--continuous` 的硬上限为 25,200 秒（7 小时）。要停止当前 SSH 前台任务，先从对应 JSONL 的 `kind=start` 记录读出本次 monitor `pid`、`start_ticks` 和 `comm`。在 Mac 另开终端，仅当远端 PID 的 `/proc` 身份仍吻合时才发送 SIGINT：

```sh
PID=MONITOR_PID START_TICKS=START_TICKS COMM=COMM
ssh -T NODE "python3 -c 'import os,signal,sys; p=int(sys.argv[1]); expected=int(sys.argv[2]); expected_comm=sys.argv[3]; comm=open(\"/proc/%d/comm\"%p).read().strip(); fields=open(\"/proc/%d/stat\"%p).read().rsplit(\") \",1)[1].split(); assert comm==expected_comm and int(fields[19])==expected; os.kill(p,signal.SIGINT)' $PID $START_TICKS $COMM"
```

把三个变量换成本次 `kind=start` 记录中的值。脚本也记录 `clock_ticks_per_sec`，便于解释 `start_ticks`。若 PID 身份已变化，assert 会阻止发送信号。脚本收到 SIGINT 后写出 `kind=end` 且 `complete=false`。不要用 `pkill` 或按名称批量停止；此操作只指向本次 observer，不接触 nitro 或任何服务。

## 离线分析

分析器在 Mac 离线运行，不联网。指定新的外置盘目录作为 OUT：

```sh
python3 tools/t017/analyzer.py /Volumes/EXTERNAL/T017-window.jsonl --out /Volumes/EXTERNAL/T017-analysis
```

输出 `summary.json`、逐块 `blocks.csv` 和 `blocks.jsonl`。hash 相同优先配对；仅当 feed 没有 hash 时才允许 seq==block 的 `offset0` 假设回退。任何 seq 值冲突时不回退。分析器保留正负 `head_minus_feed_ms`；metric 只向前配对，超过 1 秒视为缺失。相关性只纳入 `head_minus_feed_ms >= 100ms` 且指标采样不晚于对应 head、年龄不超过 1 秒的样本；每档不足 20 个样本标为 `UNKNOWN`，变量退化标为 `DEGENERATE`。head 的 wall timestamp 精度为秒，timestamp age 和最近收到 head 的 monotonic age 分开输出；前者有约 1 秒的量化误差。相关性只能表示样本关系，不能识别引擎的实际选源行为。结论为负是可接受、甚至预期的结果，不要粉饰。

## 边界和运行行为

不改 nitro、unit、feed 配置，不读取钱包/密钥，不启动引擎、bridge 或交易。采集器仅读取 `/proc` 自身的 comm/stat/status 和 `/`、`/data` 使用率；启动及每 30 秒记录 PID、comm、CPU ticks、RSS、队列/drop、心跳和 P4 窗口存在状态。`/data/census_work/P4_WINDOW` 只做存在性读取。任一盘使用率超过 85% 时停止采集且 `end.complete=false`；head timestamp 超过 2 秒会记录健康异常，不尝试重启。连接断开以退避方式重连，期间记录 disconnect epoch；采样结束时仍断开的窗口属于 censored。队列有界，溢出计数写入后续 JSONL 和结束记录。

## 本地 mock 测试

```sh
cd tools/t017
python3 -m unittest -v
```

测试使用内存构造的 WebSocket 帧和 JSONL 数据，不访问网络、节点或凭据。
