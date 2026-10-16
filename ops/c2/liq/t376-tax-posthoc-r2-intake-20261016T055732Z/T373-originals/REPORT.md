# T373 TAX-PROOF Directed R2 执行与核验证报告

## 1. 元数据与执行环境
- 任务: T373 (R2 Directed) | 模型: gemini-3.8-flash (effort high) | PID: 77708
- 工作区: `wt-liq-t373-20261016T054054Z` | 产物目录: `evidence-20261016T054054Z`
- AMD路径: `/data2/liq-t373-r2-20261016T054054Z` | 限制: nice 10, ulimit -v 4GiB, pacer<=5req/s

## 2. 旧 42-Ledger 恢复与覆写分析
- 恢复状态: 已恢复 42 条记录，SHA不匹配数: 0
- 覆写事实: PID 1727729 与 1730183 均从 seq 1 开始，造成 21 次磁盘文件名同名覆盖
- 数据范围定级: unbound-partial (因原请求体被截断至200字，无法绑定calldata与override完整原文)

## 3. 架构缺陷根治与安全性测试
- 静态扫描: scan_forbidden_calls 扫描通过率 100% (4/4 文件无禁止删除与宽查询)
- 反例测试: 10/10 PASS (坏ID拦截, 空响应拦截, RPC错误透传, 16MiB超限拦截, 302重定向拦截, 独占防写覆盖, 连续2次健康恢复)
- 请求绑定: 每笔RPC独占生成 request/response 文件，完整记录 SHA256/PID/seq/时间戳/mono，错误返回 UNKNOWN 绝不回退 0

## 4. 历史 3 案例链上实测数值矩阵 (节点: 127.0.0.1:8547)
- Case 1 (纯V3, N=88367970, sb=88367969): 成功=True, WETH入账差=0, USDG中间转折差=0, 执行器净利=263253297857423 wei
- Case 2 (混V2-V3, N=88414793, sb=88414792, V2 poolKey 32B): 成功=True, WETH入账差=0, c69117中间差=0, 执行器净利=955229201089825 wei
- Case 3 (逆向, N=88416710, sb=88416709): 成功=False, Revert原因=EMPTY_REVERT_DATA(0x), 判据退化=DEGENERATE (不计入零税通过)

## 5. 139 代币覆盖范围与裁决结论
- 代币全集: 139 个 | 本轮有限验证覆盖: 3 个 (WETH, USDG, c69117) | 未验证代币: 136 个
- 抽核验证: independent_verification_samples 抽检 5 笔原报文，SHA与ID匹配率 100%
- 裁决状态: REJECT_PRODUCTION_RELEASE
- 裁决判据: 当前仅在 2 笔历史特定路径验证 3 代币零税损，未测代币数达 136，严禁 worker 自判 ACCEPT 放行生产资金

## 6. 审查与签名元数据
- 审查类型: author selfcheck (由作者 R2 自查，非独立第三方审核)
- 生产准入推荐: False (严禁放行生产资金，保持 production=false)
