[DONE] T-001-M9：f09有效C2零发送窗口已启动并独立核验；C2未通过
唯一有效窗口window-4 UTC 2026-10-09 10:37:16Z，内部timer/adapter21600s，最早16:37:16Z；外层21660s截止16:38:16Z留正常收尾余量。
源码f09da4cb已合ea061d6a；最后独立两负一正3PASS、父新invalidNTP负例/合法正例2PASS；32真实clock smoke成功，不当六小时样本。
Ohio专属root /home/ubuntu/ohio_research/liq-l1-C2-f09-20261009T1026Z，输出data/window-4；timeout/coordinator/adapter/timer3684436/3684439/3684453/3684454，Mac mirror75129（21660s）。
父SSH实际核全部cmdline/run-start/heartbeat：sourcefreshtrue、rpc_setuperrornull、DRY_RUN、broadcasts0；adapter/timer同gate1.5rps，clock≤.2含其中，eth_call1.5不沿用旧.3。
Run-start原SHA11d7cf6cefc85076df4b5820dc4a1c9e32500a4418d50dbd90d540a9b6957643；pred EOF212398bytes，inputSHA3a0a0f1e387f37f55cfc0cde6432686300f64d4b520b175906e8515fec5f4353；原PID24301不动。
16文件manifest b4029ca38e77b41dc5e7c1744b8f7005ccd2f27e5a61b8353b3d211a19cb2cc4，远端16/16hash；finalartifact a33792c0…085ddaa，runtime060d保持。
启动后34真实clock样本LEARNED/NTP全部SYNCED；实际事件0。必须满6h且≥3真实wsNET事件及prior预测/预签/同hash派发时间线才交C2，不足报INSUFFICIENT。
初次cwd错误、window2超时无收尾余量、window3旧eth_call .3节流均保留不计；只TERM精确专属旧PID，没有删除数据/LIVE_STOP或改生产系统。
C1 R005已通过。C3 4fbb CLI草稿尚未合：Cast/localAnvil与start完整fake已有输出，BR授权路线/真实早退回执终结仍补；用户部署未放行。
证据：T001/{C2-window-START,clock-smoke,timer-CLOCK-final-review,c3-readiness}-REPORT.md；UTC预测见最新ETA。
