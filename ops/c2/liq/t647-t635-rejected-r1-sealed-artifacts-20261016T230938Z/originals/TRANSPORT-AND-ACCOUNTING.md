# 复用、帽与时间字段

冻结基线 SHA `a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32` 保持不变。`MECHANICAL-REUSE.json` 列出逐字复用的 12 个符号和原/新行号。真实 read1 硬帽段从原 HTTPTransport 提取成 read_bounded_response，仅去除/添加缩进；机械测试逐字符验证。`TRANSPORT-MINIMAL-DIFF.txt` 为 100 行 transport 范围 diff，`HEALTH-SEMANTICS-DIFF.txt` 单列健康函数变化。

保留固定 HTTP endpoint `http://192.168.3.111:8547`、target `/`、timeout15s、单次请求、无重试/重定向/fallback。HTTPTransport 保留该实现以供审查，未用它跑任何测试或连接。实际离线测试只直接调用共用 perform_http_exchange，connection 是内存 fake；HTTPResponse 本身是真实 http.client.HTTPResponse，底层 makefile 是 BytesIO。Python/Node 测试进程内阻断 socket/connect。未启动本地 HTTP server。

read1 每次最多剩余预算，无 cap+1/read；声明 Content-Length 超预算在读取前拒绝。声明 62B、实际 45B 的 EOF 保留全部 45B 并报 content_length_eof_mismatch。读满硬帽且无法确定完成时停止，不冒充 complete。request/response 字节先判累计帽再写 response；恶意 transport 超帽时不写 raw response，保留独立 contract-error 及已计入 carry 的 pending attempt，不允许重试。

通用响应 16MiB、总 payload256MiB、总 logical25000 保持原值；第4条额外压到128KiB。fixture 每次尝试前检查同一个 DIAGNOSTIC_ID `T600_SOURCE143_EXACT_TRACE_DIAGNOSTIC` 的32帽与累计帽。固定 carry 的55行/全SHA/尾hash/27计数/6309、5686、3854582全量鲜核，任何后续失败、未完成或新attempt都会改变SHA，不能重新启动余5、改diagnostic重置或跳过旧attempt。fixture锁位于本任务外置TMPDIR；正式 /data2 锁和 carry 从未打开。

perform_http_exchange 在实际函数调用位置采样：

| stage | 位置与含义 |
|---|---|
| send_attempt | 紧接 connection.request 之前；客户端开始一次发送尝试，未声称任何网络字节已发出。 |
| request_complete | connection.request 返回后；客户端调用结束，可能只是写入 OS 缓冲。 |
| headers_complete | getresponse 返回后；HTTP 状态/头解析完成。 |
| body_complete | 有界读取确认完整后。 |
| error | request/getresponse/read/close 异常位置；不补造不存在的成功阶段。 |

每点保存实际 time.monotonic_ns、time.time_ns、UTC ISO（显示到微秒）及 CLIENT_FUNCTION_BOUNDARY_NOT_WIRE 标记。精确 UTC 整数保留在 utc_ns，ISO不是纳秒精度。字段不是 mtime、外层函数猜测时间或内核抓包时间。check_timing 拒绝缺采样、错误阶段、单RPC内 UTC/monotonic 回拨；fixture循环也拒绝RPC间回拨。耗时只用于家庭客户端诊断，不用于 Ohio sender300ms。失败 attempt 的 response hashchain 行仍保留采样。close 异常另采 error；若已有主异常不覆盖主异常和partial，若读取已完成则带原始body报 close error。

新批准的纯验证器已经实现：任务scope、诊断scope、index、tracer、reader、原主请求、实际trace body、5条role/order/ID/bodySHA/字节数、N/hash、全carry绑定、帽、timeout、research固定carry/lock、全指纹及非fixture绝对输出路径。审批记录须是新 T635 路径、外部确认的文件SHA与T1签发语义；草案一律 approved=false。

**正式执行尚未接线，--run 当前无条件硬拒绝。** 未提供经批准的 host 身份、P4 边界证据路径/判断规则和旧研究writer停用证明绑定输入；代码没有猜测这些路径。validate_approval 在满足纯绑定后仍显式停止；execute_fixture 不是正式runner，禁止向它传入 HTTPTransport。未来需独审实现同 flock 下核验并消费正式边界；本次没有初始化远程目录、批准记录或研究锁，没有实际请求余5。
