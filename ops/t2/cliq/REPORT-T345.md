[ESCALATE] T345：T343 第二轮末次独审收口，数据部分收，采集器复用与完整状态不放行

2026-10-16T03:04:52.297316+00:00。T343 非作者 agy2 gemini-3.8-flash effort high actual25242 已退出，守护只确认进程结束，模型 rc=UNKNOWN；不据退出判通过。review SHA f06cbf6d9af241131d9ab7c780cc682148c4a4adfa3bb5e8bbae74befb6dfb32；43 产物 SHA/长度全部根核 0 差；T338 53 项冻结 SHA 再核 0 差。原8测试 rc0日志具名保留。

新原始抽核：直接只读 AMD 原 rpc_records，slot 行9/11、receipt行27/29，4条 request/response原字节 SHA 与 id全部相符，0新链RPC。13 V4 槽与13 receipt仅作为历史原件接收；row2事件liquidity与N−1的+3数值差0只是单点证据，部署StateLibrary源仍UNKNOWN，不能证明通用布局。12未命中不推不存在；金额边界失败未重放前缀，原因不得定性为已证。37分母不变，state4/37、adapter/tax/window/quote0/37，V4 bitmap/ticks缺13，未知PoolKey11，NOT_READY。

独审自判组件ACCEPT过宽，根收窄：候选原实现 load_checkpoint 对跳序及同序号冲突未拒。根用未改原独审探针在全新外置目录阻网复跑 rc0，实际选择block500/600而非原有效100，两个反例均成立。append-only避免旧游标覆盖的部分成立，但连续性/冲突恢复安全不足，collector复用BLOCKED，不运行新采集、不自动第三轮修审。

独审报告原AST仅扫5文件；根已补扫当前全部tools/tests共10文件，删除类调用0。另登记 LIQ-T343-REVIEW-OUTPUT-REWRITE-20261016：审查生成器先产manifest714a6893，随后同名finalize写为53adcb96，违反产物仅追加要求；最终43文件已逐SHA核，同名历史生成状态只据日志保留，不把新清单当旧清单。影响仅隔离review目录，无生产/候选改动；后续spec继续只写新版本路径。

B/C复核两轮已满：本业务最终PARTIAL_ACCEPT/NOT_READY，若需修collector或补完整状态，交一级裁定，不第三审。当前主优先T341影子v2独审仍在途，实际部署runtime原件T340已交一级转S；不部署、不起跑旧影子，0签发。

证据：ops/c2/liq/t345-state-final-close-20261016T030402Z/（原review、命令日志、43/53 SHA根核、新4raw、边界原探针复跑、完整AST扫描）。
