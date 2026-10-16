[ESCALATE] T403：07:39负载来源仍UNKNOWN，未归咎任何进程

2026-10-16T07:59:39.571878+00:00：仅按已知PID安全字段+proc IO查S0 3696337/observer2348048/WATCH2348045，不查args/cmdline/environ、不宽ps。07:49:54–56两秒样本S0与WATCH CPU/物理IO增量0；observer约12.9%单核、写约12KiB/s；整机busy约8.4%、iowait0.5%、steal0。sar在07:38–42窗口仅banner无记录。当前样本不能回推07:39尖峰，历史来源UNKNOWN。

本线MIN_OUT模型07:45起、日志归档07:44，重活AMD；07:39仅既有轻量监护SSH只读采样，未放诊断代码到实盘机。若需历史归因须当时pidstat/历史记录，不扩大查询泄露凭据。原stdout/rc：ops/c2/liq/t403-live-load-readonly-20261016T074951Z/。
