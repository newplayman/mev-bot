# 一级终审：RH 常设信封草案 R1（2026-10-14T19:05Z）

对象：`ops/c2/liq/RH-LIVE-STANDING-USER-AUTH-DRAFT-R1-20261014.md`（18:55Z）。
结论：**结构与范围 ACCEPT，需出 R2 再交终审**（下列 1–4 必改，5–6 建议）。不生效、不授权任何签发。

一级独立核实（只读）：
- CREATE 预飞 R2 根审计 `codex-t2/c2liq/rh-deploy-address-validated-r2-20261014T184217Z/root-r2-audit-20261014T1853Z.json`：chainId 0x1237、syncing=false、N=88592432 baseFee 22390000、nonce latest=pending=318、余额 1868235102377195 wei、PM 代码 24009B sha 6eb21c69…（与一级 18:3xZ 家庭节点独立读取一致）、estimate 3204112、gasLimit 4165346、fee cap 279786290820000 wei。ACCEPT 为"原生 wei 口径 CREATE 预飞 PASS"。
- 部署产物：runtime=frozen adc63869…、initcode=creation+args 789a9f87…（一级 18:33Z 已独核）。
- 预计部署实费 ≈ 3.2M×0.0224 gwei ≈ 7.2e-5 ETH；上限 2.8e-4 ETH。

## 必改
1. **部署闸去掉"经一级验收"的会后接力**：改为在原文中引用上面 R2 根审计文件路径+SHA（一级已 ACCEPT），并要求 t2-liq 在用户贴出的**同一轮**内做签前现核（nonce/余额/baseFee/同 SHA/锁独占）后即可部署。理由：codex 只认本轮用户原话，会后一级消息开启的新轮会被拒（10/12 教训）。
2. **费用上限以原生 wei 为约束口径**：日/累计/部署/冒烟/余额底线全部写成 wei 上限（注明换算参考 ETH 价与来源，仅供阅读），签发路径不依赖实时 USD 报价。minProfit 的"+$0.05"同样折成固定 WETH 原子单位余量。理由：USD 报价 UNKNOWN 会在签前把整条链路挡死（S1 R4–R8 同类教训）；wei 上限是确定性的、更保守。
3. **锁独占进预飞**：C006 与本 EOA 同 wallet 锁（TASKS 10/13 15:36Z 行）。在实际发送机补一次只读预飞：wallet flock 持有者、C006 supervisor/watcher 当前是否可能签发、旧 PROBE-LITE/控制器状态；PASS 证据写进原文引用。否则早上贴后在锁独占闸停。
4. **冒烟不必等完整 sender 四验**：早退冒烟（空 legs → BAD_LEG_COUNT、无借款/swap）允许用经审轻量发送路径，三验即可：非作者独立复核 ACCEPT + 实际发送机同 SHA 全路径只读 dry-run（到签名前一步）PASS + 一级终审；golden 回放对早退不适用。正式套利仍须完整四验。

## 建议
5. 借款币仅 WETH：R1 可保持；在给用户的摘要里写明"其他借款币需另批"，由用户决定是否现在就放宽（如 USDG）。
6. 延迟输入闸（≤1 块 / head 读龄 ≤300 ms / 积压 ≤250 ms）保留，但四验报告须给出实测分布，证明在实盘机→节点中继路径上可达成，否则 LIVE 永不触发也要如实报。

预算口径核对：钱包约 0.00187 ETH，扣部署上限后 ≈0.00159 ETH；底线与日/累计帽中最紧者为实际约束，R2 原文请写明"以较紧者为准"。

R2 目标：一级收到后 15 分钟内终审；终审通过即作为用户明早一次贴出版本（用户已睡，不叫醒）。
