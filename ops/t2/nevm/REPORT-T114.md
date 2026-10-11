[DONE] T114 — NC安全接棒控制器已验收启动，等待当前唯一子进程边界
UTC 2026-10-11T13:32:23.913689+00:00；high rc0；原交付SHA留证，原source baseline7ca84877，高档改动尚未worker commit。
- 独立9源文件SHA/3Gnosis真实raw SHA核；两项实测复跑PASS：timeout恢复、真实父暂停child呈Z。
- 高档僵尸处理已修；只STOP launcher，child自然Z后TERM+CONT父，异常finally恢复，不发signal活child。
- 新CLI mode仍是位置参数--execute，实际argparse拒绝；二级改为option，unknown child dryrun实际5/no signal证。
- 当前launcher在窗口block边界解析，无child；不误杀/stop当前launcher，15min轻量脚本等待新唯一child。
- 控制脚本59342实际ps核，启动后按fresh cmd/ppid/starttime pin重新验，失败保原run且notify。
- 后续控制步骤：安全边界→runner/launcher退出→稳定manifest/ledger→新final snapshot→全raw SHA/ID/路径核→远端bounded collector。
- 远端U26D MemAvailable9908380KiB/可用盘30797100KiB；T106目录680642764B，其它nevm659620B实际只读probe。
- 旧预同步不做续采目录；原始manifest/ledger按字节SHA保留，numeric requests_used原样不重置。
- 原请求每条URL/query等缺口仍UNKNOWN，不编造账本；30万请求/8GiB/原Oct12 06:50:21.650437Z截止保持。
- remote nice10/VM3GiB/RSS3GiB，10秒资源守护；Mac30秒有限watcher后回存原始SHA证据，不覆盖已有不同文件。
- 当前只控制器启动，尚未完成迁移、远端collector尚未核PID；完成通知后抽核实际启动/续接证据。
- control STARTED/PS_AUDIT与T2_AUDIT_T114留证；worker原交付ACCEPTED_PARTIAL_T114冻结。
- NC/ND/Sui计数观察后续全靠有限scripts，无第三档/持续模型监督；TASKS/状态板/状态更新，结束不轮询。
