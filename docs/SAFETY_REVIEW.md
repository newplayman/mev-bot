# T-007 影子实验工具链安全与合规审计报告 (Safety Review)

## 1. 核心安全红线与护栏核验

| 护栏项 | 规则要求 | 实现与防御机制 | 审计状态 |
|---|---|---|---|
| **禁止网络与非授权 RPC** | 严禁直接连网或外联，仅走本地研究端口 | 代码仅绑定 `127.0.0.1`，无任何外网请求；严禁裸 8547 端口连接 (`BARE_PORT_8547_REFUSED`) | **PASS (严格隔离)** |
| **RPC 方法只读限制** | 严禁调用交易发送或签名接口 | 白名单锁定仅允许 `{"eth_getBlockByNumber", "eth_call", "debug_traceCall", "eth_blockNumber"}`，无 `eth_send*` / `eth_sign*` | **PASS (只读白名单)** |
| **P4_WINDOW 生产窗口避让** | 生产窗口激活时绝对禁止后台活动 | 采集器与监督器双重检查 `/data/census_work/P4_WINDOW` 与 `/home/u00/tri3/RPC_PAUSE`，发现立即终止退出 (退出码 2) | **PASS (无条件避让)** |
| **节点单 Engine 互斥保护** | 同一节点同一时间最多 1 个 engine | 串行执行 Phase A 与 Phase B；启动前扫描 `/proc` 进程，发现竞争引擎立即拒绝启动 (`COMPETING_ENGINE_PROCESS_DETECTED`) | **PASS (单实例互斥)** |
| **节点根磁盘保护** | 根磁盘使用率超过 85% 立即停止 | 监督器与采集器在每次调用和定时健康检查时检测根分区，`used_pct > 85.0%` 立即终止并报错 (`ROOT_DISK_USAGE_GT_85`) | **PASS (85% 硬阈值)** |
| **节点新鲜度保护** | 节点最新区块滞后大于 1.0s 停止 | 通过 18600 网关调用 `eth_getBlockByNumber("latest", false)`，计算 `lag_s = now - block_time`，`lag_s > 1.0s` 拒绝启动与终止 | **PASS (lag <= 1.0s)** |
| **预飞 SHA 强校验 (Fail-Closed)** | 引擎二进制与全部输入文件 SHA 严格一致 | 启动前计算二进制与输入文件的 SHA256，与已知清单比对，任一不符立即终止，不在节点构建新产物 | **PASS (Fail-Closed)** |
| **禁止 Mac 路径泄漏** | 所有节点配置与命令必须完全重定位 | 节点配置全部指向 `/data/census_work/...` 与 `/home/ubuntu/hotpath/...`，彻底清除 `/Volumes/My Passport` | **PASS (无 Mac 路径)** |
| **时间门禁与独立硬截止** | 每组有效 >= 3600s，硬截止 <= 4800s，总 <= 10800s | 仅从 engine startup_ready / node_ingest 就绪开始计有效时间，未满 3600s 拒绝 COMPLETE；达硬截止自动终止，不依赖父 SSH | **PASS (多层硬截止)** |

## 2. 权限与敏感凭据审计
- **无私钥/无钱包/无签名**：本工具链不包含、不加载、不解析任何助记词、私钥或 Keystore 文件。
- **无合约部署**：绝不发起合约部署调用。
- **无生产配置修改**：只读引用现有预飞产物与输入底稿，工作产物完全隔离在 `/data/census_work/t007_shadow_expansion/` 独立目录中。
- **保留所有调试数据**：测试运行全部配置 `-p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all`，无删除操作。
