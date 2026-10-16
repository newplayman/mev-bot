# 审查局限性与审计边界说明 (LIMITATIONS)

1. **离线独立回放与 0-RPC 隔离**
   本次审查在完全隔离的本地环境下执行，拦截所有 socket 外连（0 RPC、0 WebSocket、0 SSH）。网络相关逻辑仅在 Mock 及参数校验级别审计，未连接真实节点。

2. **真实日志 0 would-send 局限**
   真实生产日志文件 `input-nodestate-events.jsonl`（7105 行）全部为内部节点状态监控（ColdStart / Extend），未包含发包候选行（would_send=true）。因此真实有效交易回放样本量为 0，依规约判定为 UNKNOWN，无法且禁止在此数据基础上得出“真实成功率≥70%”的推论。

3. **历史无代码地址 0x 返回判定边界**
   在 EVM 规范中，对未部署合约地址或历史早于部署块的高度发起 `eth_call` 会静默返回空字节 `0x`。当前 `posthoc_lite_t432.py` 工具自身未内置 `getCode` 校验或 `MIN_DEPLOYMENT_BLOCK` 约束，工具自带保证为 NONE；当前正确性依赖于生产者数据时间窗（均在合约部署之后）。已生成最小复现反例交一级处理，未在本地擅自改动源码。

4. **缺少本地编译的 frozen_encoder_module**
   生产端 Rust 编码器原件存放在 AMD 服务器 `/data2` 目录。根据当前任务 0-SSH/0-RPC 审计规则，仅能审查已落盘文件。由于本地无编译好的 Rust 模块，对于缺少 calldata 的结构化输入，脚本严格 fail-closed 标记为 UNKNOWN，绝不通过 Python 猜测编码。

5. **小样本统计置信度说明**
   单元测试中使用的 3 样本及 6 样本仅为描述性验证用例，不构成大样本统计置信度声明。
