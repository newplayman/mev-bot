# T297 K1采集raw与r2续采安全非作者独立审查报告

## 1. 审查裁决与核心结论
- RAW_INTAKE 判定: [ACCEPTED] (5392条raw/4,865,922字节Base64与SHA重算差值均为0；r1零税上下文仅具同序列余额证据，禁止生产注册与M3可执行)。
- R2_RESUME_SAFE 判定: [SAFE_TO_RUN_PENDING_ROOT_APPROVAL] (离线16项mock全部通过exit0；0新RPC；方向绑定参数已物理隔离；需root审核决定启动)。

## 2. SHA256与基准溯源核验
- 输入原件 50 项 SHA: 101eb4ea0a818316bba3f0917701d160c4413ad0df3cccf4623bb6ab93553187 (期望一致, 差值 0)。
- RAW 原件 SHA: 3cc77561f6a0b51309bf106f75b84ee4831aa3112279cb044a8d59898a33d8ae (期望一致, 差值 0)。
- r2 源码 SHA: 31ccadb3d12262b2ab85026f2893440600d0ba12f3502ca98457b2816ff95f8f | r2wrapper SHA: d1de2e1d4e2ba154cba9ed5d9648da603e8d87f58732c689adaca812b3992505 (期望一致, 差值 0)。
- 规约 01 SHA: eb27bfc22300b76ea167d6cc1f1cadb4b4cef9810cc6a3a92e37c0329eca2162 | 规约 02 SHA: d982e932ce8b82aee837ce818020c5285de7225379599fe91c07ccd36d873ac2 (全量归档)。
- 进程溯源: 作者 PID 39496 exit 0；r1 运行 PID 3737676 (exit 1) 与 PID 3741836 (exit 0)；审查 PID 69469。

## 3. RAW 数据集与 Provenance 跨文件重算 (维度 A)
- RAW 记录数: 实际=5392, 声称=5392, 差值=0；响应字节数: 实际=4865922, 声称=4865922, 差值=0。
- Base64 与 SHA 校验: 请求 mismatch=0, 响应 mismatch=0, 请求体ID mismatch=0, 响应体ID mismatch=0。
- ID 连续性: 范围 [1, 5392], 唯一性=True, 连续递增=True；非易失重复成功 key=0。
- Receipt 校验: 50 笔全覆盖 (差值 0)；9 笔未知池抽查识别 22 个 Swap 候选 (V2=2, V3=16, V4=4, 差值 0)；V4 严格取 pool_id 且未拿 PM 当池。

## 4. 状态完整度与分母退化隔离 (维度 D)
- 状态项: 总数 17/50, 查询完成 16, 需重试 1 (差值 0)；39 个池状态 complete 均为 0 (差值 0)。
- 分母群组: V2 n=4 样本不足标 [DEGENERATE] 排除合并裁决；V3 n=26 因缺少金额 quote 窗口全部 complete=0；V4 n=9 因 sentinel 全部 complete=0。

## 5. 税模拟与方向隔离审计 (维度 C)
- r1 税数据: 146 个上下文 (98零税/2短收/46UNKNOWN) 实为 72 个模拟 key (49零税/1短收/22UNKNOWN, 差值 0)；双向共用请求体，已冻结生产注册。
- r2 方向隔离: collector-r2.py:469 依据 direction 翻转 balance_order，请求体完全不同；collector-r2.py:544 过滤无方向绑定旧税，保证重新模拟。

## 6. 健康检查与续采安全机制 (维度 B、E)
- 健康全链: age>30s 或 syncing!=False 暂停 (collector-r2.py:231)；每 60s 复查且连续 2 次 normal 恢复，首次 normal 仅重置 timer 保持暂停 (collector-r2.py:219-223)；>15min 异常终止 (collector-r2.py:228)。
- 现场与时钟: 历史 19/19 均为 normal，无线上恢复现场，恢复逻辑由离线 mock 验证；时钟回退与未来头均 failclosed。
- 运行边界: MAX_RUNTIME=1020s (collector-r2.py:15)；端点锁定 127.0.0.1:8547 拒 redirect/proxy；增量 req_id 起始 5393 (collector-r2.py:119)。

## 7. 独立离线复跑证据 (维度 F)
- r1 mock 复跑: 15 passed, exit_code=0 (差值 0)；
- r2 mock 复跑: 16 passed, exit_code=0 (差值 0)；
- verify_snapshot 复跑: exit_code=0，输出与原件 diff 为 0 字节。

## 8. 缺口与后续建议
- 缺口: 1) r1 零税因方向共用不可入生产；2) 线上无真实健康波动与恢复现场；3) V2/V3/V4 池状态在缺乏外部上下文时无法达到 M3 complete。
- 建议: 保持 r1 数据不可执行状态；r2 续采脚本已具备完整安全防御与方向隔离，待 root 批准后方可触发。
