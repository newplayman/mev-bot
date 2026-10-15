[DONE] C052 agy2首用一句话冒烟有真实输出；原生model/effort分离
依据INBOX2026-10-15T18:43Z；后续一律sh ops/c2/bin/agy2，model=gemini-3.8-flash / effort=high，旧agy-task/agy-cpa停用不删。
- 首次PID52581已退出、smoke.log=0B；按零交付纪律仅重试一次，不作成功。
- 重试用既有daemonize独立会话包住同一agy2（未改agy2或换入口），launcher52901/worker52906。
- smoke-retry.log实测14B，内容严格等于AGY2_SMOKE_OK加换行，父级匹配通过；ps52906已无行。
- 首次守护52694已退出；重试守护53474亦挂3min退出守护，未派研究或生产任务。
- worker退出码UNKNOWN：agy2只打印nohup PID，不持久化子进程exit code；不冒称exit0。
- 本次证明调用产生预期回复，不证明线上实际thinking budget高低；未抓包、未扩API测试。
- key仅由agy2按既有0600文件读取并注入环境，父级/三级未打印密钥，spec无密钥引用内容；日志仅安全固定回复。
- SPEC/launch-retry.out/两次日志/ACCEPTANCE.json留在AGY2_SMOKE_20261015T1843Z；其余本线待命。
