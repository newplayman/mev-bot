# T350 (业务 T348) 影子 v3 非作者独立审查报告

- 审查时间: 2026-10-16 | 审查者模型: gemini-3.8-flash (effort high, PID 61450)
- 作者信息: 一级派Sonnet | 模型: UNKNOWN | PID: UNKNOWN
- 综合裁决: COMPONENT_VERIFIED_STAGE_C_V3_ACCEPT | 资金闸门: FUNDS_BLOCKED_OFFLINE_REVIEW_ONLY

## 1. 源码与包绑定校验 (差值均为 0)
- 源码树: /data2/liq-g2-stagec-v3-nodestate-20261016T0234Z/src-copy/worktree 与 out/SHA-v3-final-src.txt 校验 0 差 (sha256: 1ad391b0579a7384...)
- aarch64 部署包: 6 文件 SHA256SUMS 校验 0 差 (sums sha256: 89d56725258336ee...)
- 静态二进制: g2-live-shadow SHA256 0 差 (ce33e21a90a3da2a..., ELF 64-bit LSB aarch64 静态链接)
- 核心原语: g2_stage_a_runtime.rs SHA256 0 差 (6562f4314c909bb8..., 0 变更)
- 离线产物: TEST-lib-final2.txt (9c61c209a9029ab2...) 与 V3-LOOPBACK-TESTS-final2.txt (4d1ee269692b588e...) 0 差
- 实际部署 runtime: runtime.bin 长度=14231B, SHA256=adc63869382c378d... 0 差

## 2. v2 三阻断修复实测核验
- 阻断 1 (slack 上界与加法溢出): CLI 范围 [1, 16], 默认值 8, max_block_number 与 deadline 均 checked_add, 超限返 UNKNOWN
- 阻断 2 (部署 runtime 纳入回归): 5 项 deployed_runtime 负例回归全部复跑通过, 利润逐 wei 验证, gas 偏差 <= 2%
- 阻断 3 (取证覆盖防范): 文件创建强制 create_new(true), 单块多事件唯一名追加, forensics_max 上限 40, summary 不删旧文件

## 3. 安全扫描与独立测试复跑
- 禁止命令扫描: 交付与工具脚本扫描 rm/unlink/rmtree/TemporaryDirectory 违规命中数 = 0
- 独立目录复跑: 在 /data2/liq-v3-independent-retry-20261016T033736Z/test-tmp 下复跑 release 测试, 通过=37, 失败=0, rc=0
  - g2_calldata:: (含 deployed_runtime / slack / poolKey): 13 passed, 0 failed
  - g2_nodestate:: (含 EIP1898 批处理 / receipts 过滤 / 端口白名单): 14 passed, 0 failed
  - g2_relay:: + forensics: 10 passed, 0 failed

## 4. 原始 req/resp 逐字节抽核 (抽核数 = 4)
- [eth_getCode] req=115B(sha:2bab9049), resp=28500B(sha:f14eefaa), id=4
- [eth_chainId] req=59B(sha:09fabe0a), resp=42B(sha:1fb0f19b), id=1
- [eth_syncing] req=59B(sha:69f9bc99), resp=39B(sha:a429b074), id=2
- [eth_getBlockByNumber] req=82B(sha:de972079), resp=2236B(sha:f6a0850c), id=3

## 5. 判据退化声明与生产边界
- 退化项 1: universe_pool_count n=2 过小 (标 DEGENERATE), 仅覆盖 2 个 fixture 池, 排除出全网盈利性裁决
- 退化项 2: live_real_history_replay n=0 (标 DEGENERATE), 未含 RH L1 生产 gas 验证, 仅作 ABI 与流程有效性验证
- 生产准入硬线: 本次仅针对当前 2 池 v3 数据测量准入; 严禁开启真实发送, 真实链上交互与放行资金不在 scope
- 下一步行动: PROCEED_TO_ROOT_STAGE_C_FINAL_REVIEW_AND_LIVE_PREFLIGHT
