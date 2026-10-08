[DONE] R-003 已落实；T-005/T-002b 公共优先路由复核修正已验收合并
结论：普通只读方法即使能力表缺项仍先试免费公共池；Alchemy仅作兜底，显式历史状态/日志跨度/trace保持实测能力守卫。
证据：三级luna-medium提交15ea0fb0，8项定向mock通过；二级公共成功不碰Alchemy、公共失败后才兜底两项抽跑均通过。
下一步：本轮无新增网络探测；既有普查因免费源可达性暂停，保留断点等INBOX，OP继续按R-001等用户更正配置。
待批：Blockscout免费key方案已列REPORT-T005；未注册账号、未付费，当前真实最终净利仍证据不足。

## 裁决核对与修正

- 已读INBOX R-003、PROTOCOL「资源」、章程第4节，均明确免费公共池优先、Alchemy最后兜底；该规则覆盖R-001原先“Alchemy用于核验”的安排。
- 前轮已实现可编辑Base/OP端点清单、固定UA、每端点限速/共享退避、按链健康加权轮询、chainId/头块检查、方法与归档路由、日志抽样冲突显式标记、统一RPC/REST/WS台账。OP配置更正前暂停仍有效，不绕过错链等待。
- 本次复核发现能力表缺少普通读方法时，会跳过公共池直接兜底。现已修正普通读取先试公共池；显式历史状态读取（call/code/storage/balance/txcount/proof）仍识别block tag并保持已测归档范围，历史块头/交易/回执元数据不混作历史状态读。trace与日志跨度不因普通读修复而放宽。
- 兜底原因新增区分无公共配置、未验证专用方法/跨度/历史范围与公共尝试失败，不将无已验证路由一律标成实际网络尝试失败。旧台账原因保持原记录，不回溯修改。

## 实际验收

- 交付SHA `15ea0fb0dec836dcdd40ea5da6a99a35afd6dcca`、工作树clean和diff实际核实后合并；主要修改rpc_pool.py、相关mock、REPORT-T005和RPC_USAGE。
- 二级命令 `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tests/research_base:. python3 -m unittest test_rpc_pool.RpcPoolTests.test_unmeasured_ordinary_read_tries_public_before_alchemy test_rpc_pool.RpcPoolTests.test_unmeasured_ordinary_read_uses_alchemy_only_after_public_failure` 实际输出 `Ran 2 tests ... OK`；`git diff --check`无输出。
- cutoff 2026-10-08T17:41:43Z既有快照：669 attempts，其中公共RPC639、Alchemy16（占全体attempts2.39%）、REST8、WS6、OP0。只读补记Alchemy原始reason字段：`all_public_failed`12次、缺reason4次，不重算旧区间或假造缺失原因。
- RPC侧可见时间差仅有低频交错头采样，不视为稳定传播优势；免费端点实际日志429/健康503、Tenderly传输失败及Blockscout TLS EOF仍阻碍完整历史覆盖。该运行限制与本次路由实现交付分别记录。
