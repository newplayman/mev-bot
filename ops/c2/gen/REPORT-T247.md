[DONE] T247 已按裁定只改 Mac 角色监视；continuous 退出原因为连接预算耗尽，未重启

时间：2026-10-15T19:37:59.486814+00:00。一级已批分角色期望各1+同键只报一次/恢复再报；禁止生产重启/宽ps，已遵守。

监视实改：外置盘p5/first_sendable_watch.sh原位修改（原件BEFORE.sh保留），pipeline=1/expected1、continuous=0/expected1；observer不在计数，且不把continuous缺失改为健康。同一(pipeline,continuous)键抑制重复BLOCKED，键变化新报，恢复1:1发一次DONE；首条签名记录ESCALATE原条件保留。6离线桩场景实跑6/6：重复缺失→恢复、缺失角色互换、重复健康、双缺失、重复pipeline、首条signed触发；0真实SSH/通知/生产动作。bash -n过。

按已批监视方案精确重挂**仅Mac守护**：30740（身份核脚本路径+cmd SHA）及其sleep子94435退出→新bash PID10541、retained parent10540/exec46937；没动新机任何进程。19:36:00/19:37:02两次真实只读轮询均pipeline1/1 continuous0/1，新守护活。原sleep1800重复通报逻辑已移除；现60s采样、同键不重发。source SHA 26fb8db408144e9575bd5b19c7521e4306b422da32ce2cbb105ce0aa7fee54ae，仓库镜像ops/c2/gen/first_sendable_watch.sh字节相同，ROLE期望口径同步澄清。

退出归因（只读原证）：/home/ubuntu/base/c112/s0/s0.log，185字节/SHA3acdb4261e4947d8ae4d9ff1d2c6397ee2abc21748d9a8689e3405de680ce494，mtime **2026-10-15T18:21:24.687601Z**；JSON末结果 status=stopped_connection_budget、reason="six connections in one hour"、frames=1518852、positions=171、errors=139713、signed=0、broadcast=false。start_s0.sh明确将continuous stdout追加此log，角色对应成立；非observer停跑记录、不是本次人为停continuous。

精确退出秒级时点/父进程wait退出码无独立保存：以日志mtime为最后退出记录时间，不伪称精确OS退出时间；源main对该status应返回2（推导），真实wait exit仍UNKNOWN。未见独立continuous heartbeat文件；最后帧墙钟UNKNOWN。S0_STOP只stat为不存在，没有读取旁边key，也没有创建/删除STOP。底层为什么发生6次重连（4xx/超时/正常close的分布）原简短日志不含，UNKNOWN；不据此放松连接闸/重连feed。已按一级裁定保持旧continuous停，等新版与晨间本人原文一并批。

原件：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-monitor-role-t247-y2hugl2f/CONTINUOUS-EXIT-READONLY.json、CONTINUOUS-EXIT-SSH.json、APPLY.json、MONITOR-PID.json、monitor.log、CHANGE.diff、TEST-RESULT.json及6场景各stdout/RESULT。未宽ps：仅精确旧守护PID/子PID、精确新PID及指定脚本pgrep；远程只日志/心跳/STOP元数据。无生产服务启停/生产写/真实RPC/付费/钱包key读取/新feed连接。

T244 codex93560实际exit0/739.26s已交3fb75ba67、36小测/PARTIAL；其独立验收和下一步另报，不因本项监视收口遗忘代码任务。
