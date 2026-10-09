[BLOCKED] R-G02 初稿未通过验收；同级修正进行中。
- SHA c53367ee19e89a76bebfda3d22b9e4896fd1e5a7存在；已读报告/配置/原始探测/关键实现。
- gen_rh_rpc_pool.py:119 SQLite失败降级单进程限速，破坏共享预算；锁前取时间有陈旧时间戳风险。
- request:315无候选时绕过能力与cooldown筛选，不可用于并行研究。
- raw只见5k跨度，报告20k/50k及稳定2.5rps缺对应证据；dRPC100/10000阈值表述矛盾。
- Alchemy存在env即自动启用但未验证RH；str(e)有secret URL泄漏风险。
- 修正：wt-gen-rg02-fix，agy flash；RG02/REVIEW1_CN.md和FIX_SPEC.md，日志agy-fix1.log。
- 原配置不分发采用；待实际跨进程/故障/secret测试与完整原始探测再验收。
- 1小时目标仍在推进；待批事项无。
