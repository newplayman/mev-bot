[ESCALATE] T224 t2生产sender T044仅账本组件，未实现sender
- 根核manifest b34ab4618ffb… 73项，差异0；native 91660c72…与R8仅2处/3行替换，原11测试exit0核实。
- production_arb_sender.py缺失；不能启动“四验”的完整sender验证，不把原R8的90项回归当套利程序通过。
- 作者指出R8 prepare_create/parse_ledger/execute_live_create为CREATE专用，不能假传arb复用，schema不同；未绕闸或伪造sender。
- 根已知通用已审组件在create_entrypoint.py:R2FileSigner及AuditedOfficialSubmit（CREATE真实用过），可供新协调器调用；请一级裁明“复用签名/提交原语，新增arb协调器”是否属当前已贴写码范围，避免把复用高层CREATE入口当必要条件。本线不向t2指令/不另换作者。
- 最终接口/registry/current golden均仍待补；native新SHA的非作者high并最终包组织，当前仅部分交付，不提前耗整轮审计。
- EXEC R4已42SHA/根124tests0并实盘300s跑，PID1659329，自17:11:48Z；实盘已有REVERT reason/UNKNOWN0，尚无would-send。
- 本项新RPC0/key0/签发0；正式sender仍NOT_READY，SMOKE依一级17:06裁等用户，不自修。
- 根审计更正：首次把ops/...相对路径误锚候选目录，出现43个假缺失；已按仓库根重核，非交付缺文件，清单最终差异0。
