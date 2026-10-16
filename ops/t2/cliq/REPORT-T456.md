[DONE] T456 v3.1d T+30min RSS窗口实测已出，继续影子，0提交。

- 0–30min OLS 0.5027 MiB/min(n=84)；10–30min去预热 OLS 0.2877 MiB/min(n=58)。窗口末t1784.59s RSS106.50MiB；报告时t1804.54s108.797MiB，内核VmHWM289.156MiB，load0.0186。
- 首段采样约24s、后段固定20s请求调度，按实际时间OLS；严格窗口≤1800s，报告时点另列，不将内核HWM与采样峰混用。数据尚非6h稳定性证明。
- 30–60min窗T+60计算：若OLS>1MiB/min则锁定RSS>=800停线，尚未到窗末不伪判；1200MiB/持续load/端口/提交等原停线继续有效。仅STOP本run，不重启。
- 实盘PID2463797，监护33856/guard33857，RSS窗47585/guard56352；后续T+60约10:59:07Z，6h15:59:07Z。2条非税would按T1J允许计影子判据，POSTHOC实际收益尚未验证。
- 原件ops/c2/liq/t442-v31d-live-20261016T095818Z/RSS-TPLUS30MIN.json；生产钱账/真实key未触。
