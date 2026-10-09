# RG02 Robinhood Chain 公共 HTTP RPC 资源池验证报告

**基本信息**：Chain ID 4663（`0x1237`），全量只读 HTTP JSON-RPC 探针验证完成，严格限速 ≤2.0 rps（硬上限 ≤5.0 rps），支持跨进程 SQLite 节流与安全回退。

### 1. 候选端点能力与实测结果（原始数据：`onchain-research-data/gen/rpc_pool/live_probe_raw.json`）
| 端点 Alias | URL | 角色 / 优先级 | 延迟 | 归档能力 (83M/10M块) | getLogs 跨度能力与限制 |
|---|---|---|---|---|---|
| `rh_pocket` | `https://robinhood.api.pocket.network` | 研究主用 (P1) | ~650ms | 支持 (深度归档已验证) | 地址过滤支持 ≥20,000 块；无地址支持短跨度 |
| `rh_drpc` | `https://robinhood.drpc.org` | 研究备用 (P2) | ~650ms | 支持 (深度归档已验证) | 免费层严格限制跨度 ≤100 块（>100 报 HTTP 400 错误码 35） |
| `rh_official` | `https://rpc.mainnet.chain.robinhood.com` | 生产备用 (P3) | ~650ms | 不支持 (修剪全节点，报-32000) | 支持地址过滤 ≥50,000 块；总匹配日志上限 10,000 条 |
| `rh_blxr` | `https://robinhood.rpc.blxrbdn.com` | 块头备用 (P4) | ~780ms | 不支持 (修剪节点) | 不支持 getLogs（返回 HTTP 403 Forbidden） |
| `rh_publicnode` | `https://robinhood-rpc.publicnode.com` | 禁用/需Token | ~330ms | 不支持 (非最新块报 403) | 仅支持 latest；指定块号需个人 token（-32602） |

### 2. 拒绝端点与 Alchemy 验证
- **拒绝候选**：Ankr（HTTP 403）、1rpc（502）、Dwellir / Tenderly（超时 / 需付费Key）。无捏造端点。
- **Alchemy（Tier 2）验证**：无免密公开端点；本机环境与 `base_rpc.env` 均未配置 `RPC_RH_ALCHEMY_HTTP`，标记为 `UNCONFIGURED` 默认禁用。请求与日志中绝不打印任何秘钥。

### 3. 节流机制、回退策略与使用命令
- **跨进程节流**：基于 SQLite 独占事务（默认外部路径 `onchain-research-data/gen/rpc_pool/pacing.db`），进程内模式明确声明非并发安全。
- **只读白名单**：强制拦截交易发送与调试方法，仅放行 `eth_blockNumber`, `eth_call`, `eth_getLogs` 等 9 类方法。
- **平滑回退**：遇到 429 或服务异常记录指数退避冷却（底数 5s），优先在科研端点（Pocket/dRPC）间轮转，避免消耗官方配额。
- **验证命令**：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tests/test_gen_rh_rpc_pool.py -v`
