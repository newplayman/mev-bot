# 开发Agent任务书 v1.1：多RPC + Rust骨架 → 可验收探测器

请先读07实施矩阵，再读01/02/05/06。不要把骨架当完成的RH探测器。本包只授权文档/代码交付，不含访问实际主机、远端提交、真实交易、付费或七日进程的自动授权。

## 第一阶段：建立可构建基线

在用户明确给定的工作区旁建立独立目录；没有工作区就在新目录演示，不猜旧仓库路径。盘点旧组件后生成P0_EXISTING_CODE_MAP.md。禁止重写旧Go/Python系统、删除历史数据、改代理/网络或重启已有服务。

运行`tools/validate_package.py`；随后在装有Rust且可联网取依赖的主机执行`scripts/bootstrap_build.sh`。修复真实编译/测试问题、审查依赖、保存Cargo.lock和精确rustc版本。必须如实说明本交付包原本没有完成Rust编译。

先让离线DEMO工作、localhost面板可用；演示库不能当市场证据。SQLx实际链接SQLite须满足正式WAL修复门禁；不能只检查系统sqlite命令。

## 第二阶段：实现并验收真实RPC控制平面

补齐能力探针/证据TTL、RPS与throughput滑窗、同账户/同IP域限制、可恢复在途额度、计费字节账、并发singleflight、黏性WS与补洞、独立故障域核验、限额与定时停止。真实Archive/WS/Trace仍以账户小额预检为准。未知的服务商额度/能力不填默认正值。

扩展骨架的真实网络入口之前先增加只读方法、参数限制、响应验证和mock故障用例。`eth_chainId`预检成功不等于RPC能力完备。严禁裸reqwest绕router。密钥只在用户机器环境变量，日志/报告不含URL秘密。

## 第三阶段：数据与经济引擎

固定RH Nitro schema或审核官方sidecar，做Feed→L2块映射；验证V3/V4/Fables/Ramses真实池身份。先标准V3精确整数状态/报价，再处理实际V4/Hook/动态费/权限。未知模型直接UNSUPPORTED。

维护完整前缀/重组/缺口/knowledge time；实现固定路径+投入的R/C曲线，再做完整原子调用验证。补到历史不回写C时间。同资本单调度、episode去重、等待时间/冲突/自身影响限制全部验收。

## 第四阶段：正式预检及有限运行

生成真实RPC_CAPABILITIES、PRICING、COST_FORECAST、ENVIRONMENT、COVERAGE。多账户原生预算分别计算，不能以Key数判断能跑七日。明确免费范围及完整目标差额；默认paid=false。

只有用户另行授权目标机器运行且启动门禁通过，才能冻结一次168h run。所有修复/范围变更分segment，到期封存；不得为了找正收益延长。模型不支持或费用未知时不能把Q强升E/A。

## 必须提交

实际代码/锁文件/工具链、真实Rust及集成测试日志、安全检查、能力与预算实测、未完成矩阵、数据kind、是否实际开始采集和准确截止UTC、零签名/零广播证据。未跑就写NOT_RUN，不写PASS；七日未满不写MARKET_7D_COMPLETE。
