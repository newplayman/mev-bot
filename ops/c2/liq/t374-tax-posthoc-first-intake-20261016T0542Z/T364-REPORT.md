# T364 完整 Swap 代币税实证执行报告

## 1. 核心结论与状态判定
- 任务标识: T364 (TAX-PROOF 完整 swap 代币税实证) | 执行器实际 PID: 58054
- 执行裁决: ACCEPT_TAX_PROOF_EVIDENCE (成功用例 2/3 笔，退化状态 DEGENERATE=False)
- 宇宙分母覆盖: 总代币数 139 个 (299 池: 266 V3 + 33 V2)，当前实测覆盖 3 个，剩余未测 136 个待长跑覆盖
- 生产登记准入: 所有 139 个代币保持 production_eligible=false (严禁自动越权解闸，仅输出候选建议)

## 2. 真实执行保真度与合约对齐
- 执行器地址: 0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe (Runtime 14231 字节，SHA256: adc63869382c...)
- 发起者与 Origin: 链上已证 EOA Owner 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A (非合约发起，保留真实 tx.origin)
- 状态覆盖: 注入真实部署 runtime 与 slot 0 (owner), slot 1 (0), slot 2 (locked=1)，显式标明 LAB_OVERRIDE
- 协议修后 Calldata: V2 poolKey 编码 32 字节 (uint24 feeBps=30)，maxBlockNumber=stateBlock+8，minProfit=0 诊断

## 3. 代币税逐腿观测与实证数据
- 用例 1 (CASE_1_V3_V3, N=88367970, stateBlock=88367969, 纯 V3 路线):
  * WETH 入池增量: +211025053499111183 wei vs 转账 211025053499111183 wei (损耗 0, 税率 0 bps)
  * USDG 中间损耗: 出池 525459917 单元 vs 入池 525459917 单元 (损耗 0, 税率 0 bps, 判定: ZERO_TAX_PROVEN)
- 用例 2 (CASE_2_V2_V3, N=88414793, stateBlock=88414792, V2+V3 混合路线):
  * WETH 入池增量: +449735970480069620 wei vs 转账 449735970480069620 wei (损耗 0, 税率 0 bps)
  * c69117 中间损耗: 逐腿出入差值 0 (损耗 0, 税率 0 bps, 判定: ZERO_TAX_PROVEN)
- 用例 3 (CASE_3_REV_V3_V3, N=88416710, stateBlock=88416709, 逆向路线):
  * 执行结果: 回滚 (EMPTY_REVERT_DATA)，税证据不满足，诚实标记 BLOCKED，无零税实证外推

## 4. 离线反例与安全扫描审计
- 离线反例检验: 5/5 全部通过 (错 RPC/id 拒回 0 余额、错 stateBlock 拒收、空 runtime 拒收、跨代币不继承、非全 swap 拒标零税)
- 破坏性调用扫描: 全脚本禁止删除扫描完成，命中次数 0，判定: CLEAN (已杜绝所有破坏性删除系统调用)
- 网络与命令账本: 记录 42 条 RPC 请求原字节与 SHA256，所有子进程以原生 returncode 记录 (无覆写)

## 5. 产物清单与交付索引
- review.json: SHA256 记录并关联真实 PID 58054
- token_matrix.json: 包含全量 139 代币矩阵，3 个实测代币附带精确 evidence_scope
- token_denominator.json: 宇宙 299 池与 139 代币去重索引
