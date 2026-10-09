[DONE] 只读clock smoke完成；该结果只验证真实RPC/observer/chrony输入，不是C2窗口或验收。
冻结源码快照 `ef4efe6c7a98b77b2d991933b52aa8060c7eecf8` 的 `rpc.py` SHA256 `1cb2ba9f78f5eaee04eb13859237bb02bce9c3aff0a4c83f2b2ed883df28144a`、`clock_calibration.py` SHA256 `9b55880c2e6a789683f17404bbf54927f276bb2699e3d2d44ccacafe0df35962`；未修改该worktree。
新Ohio专属root：`/home/ubuntu/ohio_research/liq-clock-smoke-ef4efe6c-20261009T1016Z`。使用既有 `.../minimal-final/.venv/bin/python`（Python 3.12.3），上传仅有bot namespace、rpc.py、clock_calibration.py和clock_smoke.py；无需合约配置，不复制整config。代码SHA见本报告末尾。
仅访问公开官方HTTP RPC `rpc.mainnet.chain.robinhood.com` 的 `eth_getBlockByNumber(latest,false)` 与只读 `/usr/bin/chronyc tracking`；不连接feed/ws、不触及PID24301、不读~/rh、不发交易/签名。
命令通过SSH在指定root前台运行，最多178秒、最多50 HTTP、32 samples、start interval 5.39秒；runner EXIT_CODE=0，32成功snapshot/32 HTTP响应/0重试/0失败/0个429。完整命令stdout/stderr外置留存。
32个请求起点间隔5.389559608–5.390382552秒；总观测跨度167.077秒。块号84079783→84081420，时间戳1791541055→1791541222，两个端点header hash及全部32个block hash保存在原始观测。
32/32 chronyc tracking exit0，stratum 4，Leap Normal，最大root dispersion 0.182ms；每次完整stdout/stderr及digest均保留。
冻结observer最终状态LEARNED：offset估计−714.498ms，uncertainty 140.084ms，interval [−854.581,−574.414]ms，timestamp resolution 1000ms，median block interval 99.873ms，phase bins 10，NTP status SYNCED。未将此称为C2通过。
原始证据镜像 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-contract-T001/clock-smoke/evidence/data/`：observations.jsonl SHA256 `b1052c944baef7ce2c79998f87386effba23a0a6da952f9cec5ef4bad4c4e521`；rpc-responses.jsonl SHA256 `b1c1b4891f5d5a52468e35519569ddac0f433fc67c0702f72a21489f1692ff56`。
chrony-raw.jsonl SHA256 `3548e01b489a265244e9bd187fd84f17f003cdd76b164352de691776fac9ff68`；http-attempts.jsonl SHA256 `f0a9ccc3d4eac06b77cb7d8aa0a5e9b191d08fc775384d9512169cbf71420b6f`；calibration.json SHA256 `abbc7803a138c24c2dd496693571ffb72e99bb551da2ae97bca6013fbdf9c7d5`；summary/stdout SHA256 `e2a4469189b7a6406f6732a30759227e793bb1b54ba9d4bfa989316501746169`；stderr为空，SHA256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`。
上传源码：`rpc.py`、`clock_calibration.py`哈希同冻结源；`clock_smoke.py` SHA256 `66758868636f5596f431333a34f1dbaf2c5802ae627554fa846c0c73ef53e7a2`。Ohio端哈希逐一相同。远端进程已自然退出，旧观察进程/24301未停。
