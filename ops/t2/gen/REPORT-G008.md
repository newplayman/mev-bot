[NOT READY] G-008 Phase 2 公开 Orders API 采集机制交付；长跑采集仍未就绪 (NOT READY)，待 Luna 报价/成交模块就绪及上级评审。

## 1. 任务范围与 Phase 2 机制交付
- **工作区与分支**：隔离工作树 `wt-gen-g008`，独立分支 `gen/g008-uniswapx`。
- **定位边界**：仅交付受控公开 Orders API 采集机制（公用池链头比对、已知哈希轮询、动态字段无损刷新、原始响应逐字节落盘与有效覆盖核算）。
- **两组独立实测证据隔离 (Probe Evidence)**：上级实测探测 1 (`orderStatus=open`) 返空 `{"orders":[]}`；探测 2 (无状态过滤) 返 3 笔 filled 订单。两组探测严格隔离，且实测 3 笔订单 `fillBlock < decayStartBlock`，判定为独占期成交，已严格排除在公开竞争分母外。不宣称支持分页。
- **原始响应落盘与事件关联**：HTTP 响应原文逐字节写至外部 `raw/` 唯一 UTC 文件，SHA256、状态码与路径由 JSONL 事件严格引用，仓内零落盘。
- **限速与 429 覆盖率核算**：发现 `<= 1.0 rps`，已知哈希轮询 `<= 2.0 rps`，总计 `<= 4.0 rps` (burst=1.0)；429 立即停轮询冷却。有效覆盖率严格排除 429 冷却与错误区间，支持 UTC 截止时间正常停止。
- **下游 Luna 模块与共享 RPC 池接入**：通过 typed Protocol `LunaIntegrationHook` 预留纯通知解耦接口，杜绝伪造报价与虚假 PnL；共享 RPC 池仅使用 `RhRpcPool(pacing_db=..., opt_in_alchemy=False)` 查询链头，绝不修改共享池与库。

## 2. 离线定向测试验证
- **测试结果**：25 项定向离线测试全部通过（耗时 0.43s，`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider tests/test_gen_g008_uniswapx_collect.py -v`）。
- **覆盖内容**：原始响应落盘/事件关联、两组探测隔离、独占成交判定、动态字段全量刷新与首次发现标识保留、细分限速令牌桶、429 排除有效覆盖、UTC 截止时间停止、多输出腿代币隔离、Luna 模块边界与 Mock RPC 池。零外部网络调用。

## 3. 已知未完成事项 (Known Incompleteness)
1. **AMM 路由报价模块 (QuoterV2)**：正在由 Luna 独立实现，采集层严禁伪造报价。
2. **循环内链上回执对账 (In-loop Fill Reconciliation)**：正在由 Luna 独立实现，采集层 API filled 状态仅作为观察记录。
3. **>=12h 长跑采集**：由于上述模块正在由 Luna 并行研发中，长跑采集仍处于 NOT READY 状态，需待模块完备并获上级评审批准后方可执行。
