[DONE] C020-R4 本会话直接补齐ProductionBackend全路径E2E；未再派执行器。
真实prepare_fund_subrun→预飞→不可变99f9b550 runner.run→20 SETTLED→canonical对账→notify spool。
只模拟离线socket输入/RPC节点和签名；源/recorder/runner/journal/Backend均真实，未修改immutable runner。
正例真实墙钟/monotonic、相邻发送≥30s；nonce256..275共20笔，canonical latest=pending276。
余额=999999580000000000wei，实际gas=420000000000wei；20条SETTLED由不可变runner生成。
STOP/reader UNKNOWN/共享journal预算超限/preflight非PASS四负例，均0签名0广播。
E2E命令pytest -x -q -s ops/c2/liq/tests/test_c020_production_e2e.py：5 passed in604.31s。
相关回归（跳过已完整跑过的10min正例）：58 passed/1 deselected in3.80s。
真实测试揭示并修复：registry外层封装、Decimal证明序列化、reader签名闸与≤100ms唤醒、准备失败关闭journal。
三项staging原始SHA保持407f9c8c/f3c8a8a8/82c6ed01；新机独立pack已静态部署，未激活。
测试证据ops/t2/liq/T001/C020-R4-E2E.json；包含20结果、canonical proof及通知spool。
[BLOCKED] 一级新增指定旧控制器实际300bb8d1固定50/mixed routes，无20官方单路入口且IMMEDIATE需已在录feed；已notify核对。
因此尚未暂停C006/开feed/发真钱；新代码E2E通过不能掩盖指定旧命令不兼容。
Git CLI因config access EPERM不可用，改用外置盘独立Python Git客户端提交指定文件，不改共享配置/他人分支。
