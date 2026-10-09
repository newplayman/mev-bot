[DONE] R-G05指定文件引用加载代码已合入；在跑进程使用状态另行验证。
- worker62723ad2合父53e7e190，仅gen_rh_rpc_pool.py/rh_rpc_pool.json/相关tests；27 passed,1 deselected（跳过唯一live smoke）。
- 父实际抽验指定file与disabled optin：2 passed,24 deselected；新literalTrue保留测试2个参数case：2 passed,26 deselected；没有真实RPC。
- 环境变量优先；缺失时仅解析指定file内指定key，空变量明确禁file fallback；不source/eval，不打印URL/token/异常repr。
- 实际R0513:23链0x1237及head成功，但初次重probe实际4次非2/1，原偏差、工具stdout转录和执行源码重建SHA仍留REPORT-RG05-REPROBE.md。
- 仅chain/head gate赋予HEAD能力；实际JSON archive/call/log UNKNOWN继续不可路由，已独立验证literalTrue可保留。
- 已running G002b PID22557未重启、未接入新loader；不能宣称其正在用Alchemy bulk。未来G008单共享pool可正常startup使用HEAD fallback，startup与runtime计数分开。
- public pinned客户端要禁Alchemy应在自己的config副本设ep.opt_in=false，避免disabled标记被startup重新启用；不改其他任务脚本。
- 后续：有需要再按已授权只读能力验证档案/log/call，未取得成功前保持关闭；兜底占比目标<10%，不可把probe计入runtime比例。
