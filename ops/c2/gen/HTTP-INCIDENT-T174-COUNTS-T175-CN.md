# T175 误跑公共HTTP日志对账（0新请求）

2026-10-15T06:28:33.528038+00:00。一级06:25Z独立核实：Base nonce2/2、RH nonce318、dRPC今日0CU、money-procs0，资金/签发/付费副作用已排除。

|日志目标/事件|数量|证据判定|
|---|---:|---|
|publicnode HTTP403|1条|test_gen_c112_base_shadow.py:129–178用patch _post_keepalive返回fixture；非新请求|
|drpc receipt fallback|5条|同文件receipt测试rpc_call mock；其中500错误1条为DRPC_500_ERROR夹具；非已证发送|
|getLogs archive403处理错误|3条|archive_fail_rpc直接抛模拟错误；不等于HTTP发送|
|HTTP Error429|2条|同文件:417–451 flappy_rpc直接抛RuntimeError；非新请求|
|head HTTP429|1条|head scheduler坏返回反例的MockGate异常；非新请求|
|allnodes.com URL|1次提及|403夹具正文中的说明链接，未fetch|
|127.0.0.1本地server构造|2次|ThreadingHTTPServer开socket即被test_observer_head_scheduler.py:48–52拦截；非对外连接|
|可证外部HTTP发送记录|0条|日志没有访问日志/抓包；不据此声称全局实际请求=0|

- 全局socket.connect/connect_ex审计钩子来自test_s0_page_progress_bound.py:44–55；此次两次socket异常均本机server创建，日志无外部connect拒绝条目。导入期/未记录子进程的外部请求总数仍UNKNOWN，日志不能补算。
- 删除异常144条明确是被拦截的attempt：shutil.rmtree143、os.remove1；不能将TemporaryDirectory栈81当删除成功次数，不能证明所有临时文件未删。
- 原始提取与逐行依据：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-block-bind-independent-0g0htfew/ROOT-HTTP-LOG-EXTRACT.json、ROOT-HTTP-INCIDENT-COUNTS.json；对应stderr log20–42、330、2302–2331。
- 不为补数量再打公共RPC、不据fixture429改生产暂停。原误跑仍拒收，后续仅锁定class或显式模块名单，禁止discovery。
