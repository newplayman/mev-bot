[DONE] C063 K1-7D按一级暂停-恢复新护栏派接续
UTC 2026-10-15T22:07:45Z。一级22:06Z明确同步为瞬时抖动并授权断点继续，覆盖C062不自动重派的旧决定。
- 业务健康异常即暂停；每60s一组健康复查，连续2次正常恢复；连续异常>15min才终止报。仍chain4663/执行头age<=30s、健康不缓存，不扩次数帽或速率。
- HTTP/transport/chain不符/坏JSON等仍保持旧停止闸，不按同步抖动无限重试。全任务截止10/16 07:34:35Z优先，未顺延。
- 已派第二档codex CLI gpt-6-luna/xhigh，第2次的协议变更接续，非新质量重试；CLI24995/launcher24994/20min守护25243，短截止22:27:45Z。
- spec要求真实缓存样本、暂停状态机离线保留fixture边界验证、真实启动健康原文、真worker与exact PID/start/path守护；不凭计划通过。AMD新唯一目录拟luna-pause-resume/，实际PID/OUT待交后实核。
- 复用10/08-09共310K1分类与10/10已采raw，source SHA/来源seq保留，不重复业务网络请求、不改旧目录、不动生产服务；仍只AMD127.0.0.1:8547，nice>=10/AS<=4GiB/2CPU/单网<=5rps。
- 七日研究未完成，容量/15%稳定性/胜率先验全部UNKNOWN；历史质量失败agy2/luna1不变。
spec：K1_7D_20261015T193435Z/SPEC-LUNA-PAUSE-RESUME.md，SHA543cc3ea37408ec671f302391b95b8d3582d9db0bcf0b3f9f01872dd2ca23e8a。
下一步收CLI通知后验新护栏实际代码/fixture/raw/后台身份，并挂AMD退出通知守护。未开始新研究线。
