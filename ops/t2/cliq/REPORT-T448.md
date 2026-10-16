[ESCALATE] T448 v3.1d实际ARM首10min RSS实测已报，尚不能宣称平台。

- 起跑09:59:07Z/PID2463797，10min窗口内n=26，首62.973MiB→末111.801MiB(最后采样t=597.82s)，OLS 2.4179MiB/min，采样min/max=62.973/137.719MiB。非单调、有回落，样本峰不是内核HWM；6h趋势继续监护。
- 采样精度披露：设置20s sleep，但SSH/解析开销使实际中位间隔23.771s；未达到严格每20s，OLS用实际时间。原timer第27点t621.8越出10min给OLS2.1377，原件保留；本严格窗口只取≤600s，不混用。
- 过程无停令触发，9642/8548各1、submit/broadcast0、load低于1.8/RSS低1200。首2would按T1J10:06可计影子判据，尚无POSTHOC收益证明；初期截断率仍偏高，6h才判。
- 原件FIRST10MIN-RSS-STRICT-WINDOW.json、RSS-SAMPLES-20S.jsonl；不得以10min结果外推长期无泄漏。接下来补独立严格20s采样以去掉SSH采样间隔偏差，生产影子不重启不改。
