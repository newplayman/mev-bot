[DONE] C030B第二轮：离线consumer与同controller演练接受；生产运行/重连语义UNKNOWN，不再第三轮

- R2 agy medium45662已退出；commit d092f3a0，工作树clean，4个自有文件diff已审，未改controller/已审v2/发送路径。
- 实核SHA：source2a4fa972 / CLI3c85b6b8 / candidate17e8f260；controller ff044a63 / manifest4d5032b7保持候选基准。
- 原始日志35 passed/3.47s、相关回归85 passed/1 deselected/5.84s、offline CLI exit0均核存在；不是只凭执行器结论。
- c2复跑 `TMPDIR=<外置>/tmp python3 -m pytest -q ops/c2/liq/tests/test_c030b_hub_trigger.py -k 'controller_rehearsal_gates or gap_after_ready or ram_queue_overflow or positive_capacities'` →4 passed/31 deselected in0.64s。
- 修复已证：transaction_count来自真实socket事件；QueueBox提供原controller .queue.mutex；gap/error/close/stale在arm和消费前后拒；0/负/布尔容量拒。
- 原C020Controller.run与正常构造的HubProductionBackend走真实AF_UNIX；17闸演练PASS，sign/key/send回调一旦被调用就失败。RPC读/host-package输出为显式惰性夹具，未证明生产RPC或提交鉴权。
- 逐个注入route不匹配、预算超限、journal未决nonce、wallet lease忙，在原控制闸拒；不是callable断言。解压录制逐JSON行核无calldata/raw_tx。
- RAM队列经实际已审runtime加载/注入并读出RecorderStop，完整runtime自动重连/持续录制语义仍UNKNOWN，未证明生产就绪。
- 接受范围：离线订阅组件、接口兼容、arm/gap边界及controller演练；两个run/execute硬阻断保留。无部署/激活/签名/发送。
- 依赖C037 ff044a63快照；C038正在改变主controller/runner配置接口。组件保留在独立已提交分支，等C038接口稳定后核兼容/pin并择取合入，避免将旧接口假定为当前生产接口；不再给C030B第三轮返修。
- 下一项已派：C036缓存口径验收agy medium64909；live-coverage ada0d904 Rust补证agy medium64920，依据一级06:16Z指令及PROTOCOL §5算力规则nice10，不是用户本人授权。
- 原始复跑证据：外置c2liq/c030b-r2-medium-20261013/c2-review-pytest.log；相关测试/CLI日志同目录。
