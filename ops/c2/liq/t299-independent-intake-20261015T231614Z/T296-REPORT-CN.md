# T296 跨块6块验证非作者独立审查报告

## 1. 审计身份溯源与原件校验
- 派单 PID: 63696 (PPID: 63026); 审查模型: gemini-3.8-flash (High native), 档1第1次
- 规约 SHA: 01_DEV=eb27bfc2, 02_ACCEPT=d982e932, G004=2595f4f0, GATE=b519ca0b
- 候选: d3-111-claude:/data2/liq-g2-crossblock-20261015T224409Z (只读)
- MANIFEST=b308ff6e, RESULT=04595b19, binary=b4d7ed41, 父C=bc7e30d2, ledger=504ba0aa
- 100个原件产物、6个源码pins(lock=8bb786b5, runtime=4318178e)逐项比对: 匹配100, 差值0
- 静态安全扫描: 0 rm/unlink/shutil/replace, 0 宽ps/environ, 0 私钥或签名明文落盘日志

## 2. REVM 跨块真实性与状态重算
- 架构: carried REVM 在块间通过 DatabaseCommit::commit 延续状态(m4_g1_crossblock.rs:619)
- 首触边界: 启动仅预载2池12槽, 新槽按需插入, 不存在未来值覆盖常驻槽(578-582行)
- 冷启动: 88142046仅取47.parentHash, 父头置零[0u8; 32], 未冒充已获取父header
- 空账户: 0xe914..@47与0xa399..@50已由一级家庭节点核实(code 0x, bal 0, nonce 0)
- O1 池槽重算: 相等21, 不等0, 差值0; O2 每tx后重算: 相等231, 不等0, 差值0
- 块末池槽重算: 相等21, 不等0, 差值0; 全量检索相等1, 不等0, 未追踪NA=5
- 差异隔离: 存储差异全部275处且仅限于 ArbOS 系统账户 0xa4b05fff..., 非池非系统账户差值0

## 3. 机会发现与阶段 B 逐 wei 比对
- 写集合驱动: 块47 tx3 触发 V3 写入, 启动搜索(搜索总计3次, 块47tx3/48tx9/50tx15)
- 块47 tx3 唯一候选: in=17915695738332315, out=17919371720774918, gross=3675982442603 wei
- 对照阶段 B 独立管线前置状态: in差值=0, out差值=0, gross差值=0 (逐wei绝对一致)
- 块48 tx9: 竞争者提前取走机会, 写入V3+V2, 搜索结果为0候选; 块50 tx15为0候选
- 影子发送: would_send=1, submit_attempts=0, broadcast=0, 外部网络连接=0, 签名正文未落盘

## 4. 负例有效性与退化判据辨识
- tamper_47: 触发 Reorg(parent_hash_mismatch), epoch 1->2, 候选 1->0, 具有充分区分度
- drop_47: 触发 Gap(expected 47, got 48), epoch 1->2, 候选 1->0, 具有充分区分度
- drop_47_naive: 无闸对照组产生O1池5不等, O2 71不等, 虚假候选4059560410389 wei被oracle拦截
- drop_49 与 tamper_50: 基线在对应块本来候选为0, 候选抑制为0->0, 标记为 DEGENERATE 并排除出总判
- 异常恢复: Gap/Reorg 后池标为 UNKNOWN, 跳过搜索, 经独立当块 prestate 重同步后恢复 Extend

## 5. 网络局限、独立复现与审查决裁
- 首触拉取耗时: 6块共拉取160账户529槽, 本地读取耗时18.13ms, p50在7.7-8.9us, 纯属本地文件模拟
- 生产局限: 依赖离线 prestate 清单, 实盘遇到未缓存状态将产生未知网络 RTT, 侵入微秒热路径
- 未建模限制: 余额、nonce、fee_charge、ArbOS 系统调用均不建模, 池正确不代表全局状态正确
- 独立复现: 在 AMD /data2/liq-crossblock-independent-20261015T230026Z 复现4场景, exit均为0
- 二进制不可篡改: 执行前后 SHA256 均为 b4d7ed412a0e75f265fd35dc880331b1661e32a8442c777f245e8c208934f31d
- 审查结论: 6块跨块状态延续与机会发现通过; 严禁外推盈利或完整K1; 实盘未放行。
