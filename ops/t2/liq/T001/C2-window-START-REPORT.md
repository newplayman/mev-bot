[DONE] C2有效窗口已启动；六小时及三真实事件验收仍待

截至 2026-10-09 10:40:58Z，唯一有效窗口 window-4 已运行约 3m42s；本报告记录启动与初检，不代表 C2 通过。
固定源码快照：liq/l1-timing-fix `f09da4cb5d0e87cde33c5254cab4d946fd5279cc`；工作树 clean。远端最小 bundle 16 文件，不含 `.env`/密钥/整份 config；复用 `/home/ubuntu/ohio_research/liq-l1-T001-final/minimal-final/.venv/bin/python`。
新专属 root：`/home/ubuntu/ohio_research/liq-l1-C2-f09-20261009T1026Z/`；代码 `code/`，新输入 `input/`，当前窗口输出 `data/window-4/`。旧尝试及输出均保留在同一 data 根下，不计本窗口。
SHA-256 manifest：`b4029ca38e77b41dc5e7c1744b8f7005ccd2f27e5a61b8353b3d211a19cb2cc4`；远端逐文件重算16/16通过。最终 artifact `code/contracts/LiqWsNet.json`：`a33792c06602d0c53558125a107a5db9a41b0a1fe0f91c76af906dcfa085ddaa`；runtime `3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f`。
Run-start UTC `2026-10-09T10:37:16Z`，内部timer/adapter duration各21600s，预期自然截止约16:37:16Z；外层 timeout 21660s，从10:37:16Z起、预计16:38:16Z硬截止，为尾部心跳留60s余量。local mirror PID75129/SID75129，start 10:37:03Z，21660s，预期16:38:03Z。
Ohio进程：timeout/coordinator/adapter/timer PID `3684436/3684439/3684453/3684454`；远端 `ps lstart`确认均于10:37:16Z启动。运行命令为 `cd $root/code` 后调用固定 `scripts/liq_wsnet/observe_6h.sh`；所有输入输出均在该新root。
Run-start SHA `11d7cf6cefc85076df4b5820dc4a1c9e32500a4418d50dbd90d540a9b6957643`；初始预测offset `212398` bytes、输入SHA `3a0a0f1e387f37f55cfc0cde6432686300f64d4b520b175906e8515fec5f4353`，source heartbeat PID24301。
预算：read-only HTTP总gate 1.5 rps（adapter/timer共用 `rpc-rate.lock`，最小间隔约0.667s）；`eth_call` 设1.5 rps同gate，clock每≥5.37s采样计入总量。`LIQ_GAS_LIMIT=1200000` / `REVIEWED`（引用final060d五笔receipt最大770833）；min profit 1,000,000 raw USDG；每日paper gas预算$2，event limit 3，1个进程内临时nonce signer。endpoint只读HTTP，不连feed/ws。
启动初检：compileall及CLI/adapter `--help`通过；window-4 185 timer心跳、185 adapter周期，source fresh，0事件、0调用、`broadcasts=0`、无错误日志；ETH_CALL_RPS=1.5已从进程argv核实。真实source PID24301未停止，24301以外未动用钱包/密钥。
截至10:40:41Z，clock observations 34/34 NTP SYNCED；root dispersion最大0.196ms，估计 offset `-819.592ms`、uncertainty `137.455ms`、span `199.926s`，状态LEARNED。`clock-calibration.json` SHA `b386d1912d076faa855b0865ad98d5859ea9620c64cb50bc621542c08ed8a50f`；observations SHA `6876fb3361f0040fff4fa2325069347e86e3e372c213764d5abfb21c54bd4155`，含请求/响应ns、block/hash/timestamp和每行tracking摘要。
当前原始输出目录：`/home/ubuntu/ohio_research/liq-l1-C2-f09-20261009T1026Z/data/window-4/`；heartbeat捕获SHA分别 `8085ff2376dbe2d6b2d7f33e4bebf2f65a8af8e363fcaab2a968044f88e25740`（timer）与`d990fa9aadd1dfc076e62f3707f79c0d608b179350f3883bed6514c042d0013e`（adapter），仅为10:40:41Z时刻哈希，后续文件继续append。
三次被保留但不计窗的尝试：首次cwd错误导致模块未加载；window-2的外层超时缺收尾余量；window-3的eth_call gate为0.3 rps。首次失败进程自行退出；window-2/3均核验专属PID后TERM；三次均无广播，当前仅window-4在跑。父级应独立SSH复核PID、哈希和后续窗口审计；C2验收待满21600s及window auditor。

- 父10:52:53Z独立SSH核四PID存活；clock155样本LEARNED/uncertainty62.317ms、广播0、实际source事件0；timer events_seen=2是预测排程，不算真实事件。原始快照 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-c2-window4-20261009T1053Z-parent.json` SHA256 `c76fc84d78ebaa7371dec562fa33c86de536dcc26ed869dbd79e4f20514c4291`。

- 镜像发生SSH故障，source失鲜10:57:07Z→11:34:58Z；11:34:49Z有界恢复PID92879，窗口未重启；详细实际命令/原始SHA见REPORT-T001-M11.md，失鲜不计有效事件覆盖。
