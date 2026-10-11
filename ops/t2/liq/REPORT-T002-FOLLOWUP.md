[BLOCKED] T-002 FOLLOWUP — 28 条 wsNET 清算交易卖腿回放

- 实际结论：INCOMPLETE；28/28 交易身份有校验，36 个 swap event，0 个卖腿可由已验证 pool 绑定到 wsNET。
- V4 事件 poolId 共 3 个；其中 2 个有 canonical Initialize，主池 `0x0d662a...db33deb3` 缺绑定；扫描 2,843 个 10,000-block 范围，区间 50,263,821–78,693,820，未覆盖更早区块。
- 状态采集 28/28；T−528 区块实测时间差 53–57 秒，B+6000 实测 603–626 秒；无冲突状态行。
- Tick 查询为 2 个快照、1 个无 hook poolId；主池初始化、currency/fee/hook、±5% tick/liquidityNet 仍 UNKNOWN，hook 池仅记录。
- 504/504 场景 UNKNOWN；18/18 参数档 `DEGENERATE`（每档 eligible n=0，门槛 n=5），全部排除总判；总判 INCOMPLETE。
- USD 净收益和中位数、总和、胜率、10 分钟剩余库存估值、gas USD 折算、30 日清算频率及日净收益均 UNKNOWN；未假设 USDG=USD，也未把 28 条当作 30 日频率。
- 结论为负是可接受、甚至预期的结果；不粉饰。当前数据既不支持正收益，也不支持负收益或可行性判断。
- 三笔真实样本的区块身份、交易索引与 block/receipt/trace response SHA 在外部 `REPORT-LH1-FOLLOWUP.md` 中；原始来源 SHA 与请求账本在 `lh1-source-sha256.json`。
- 测试：远端命令 `nice -n 10 prlimit --as=4294967296:4294967296 -- python3 -m pytest -q ...`，11 个指定测试模块，54 passed / 0 failed（0.27 s）；完整命令在 `repro-commands.txt`。
- 重活实际运行在 `d3-111-claude`/`amd-mi50`，Python 3.12.3；preflight 可用内存约 15 GiB、根盘使用 45%。各任务 `nice 10`、单线程、`prlimit` 4 GiB；采集 RSS 26,592 KiB，tick 25,344 KiB，重算 25,756 KiB。
- 执行偏差：15:08Z 单独执行一次只读 `lh1_head_gate.py` 时未先持有共享锁，返回 chainId 4663、head lag 1.86 秒；该次没有请求历史数据。后续 Initialize、状态和 tick RPC 均由脚本持有共享锁并经 freshness gate。
- 离线重算 RSS 25,756 KiB、0.28 s；原始扫描到已落盘检查点后协作 SIGINT 停止，未硬杀；其余采集/重算任务 exit 0，无已知遗留 worker。
- 代码/测试 SHA：`lh1_followup_state.py` 96c526de54b81bf30df8b6636eb6e39a0557b920c57573175c6043da274e8a12；`test_lh1_followup_state.py` c56f7240d91051d8546d0e4486661b203810425af7e2928fb83e90516f400911。
- 产物外置版本目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/lh1_followup_20261011T1517Z_v3/`；14 个 allowlisted 文件已传输并核对 SHA。
- 输出 SHA：`lh1-summary.json` f19b1e4fbe2f4477f289eb06f12d0bf930fa1ffaf4cd6cada6822f1d7322e8db；`lh1-source-sha256.json` ec70e3f168a37d19be03e414746e618db681779970f3bd2f630043cfb320a304；命令包 dd4ad794fd2e30c03adc004485a2c0990b580fa8af4e94681ca6845ae3494132。
- 实际采集/重算命令按上述目录内 `repro-commands.txt`；源 ABI：[IPoolManager](https://github.com/Uniswap/v4-core/blob/main/src/interfaces/IPoolManager.sol)，存储布局：[StateLibrary](https://github.com/Uniswap/v4-core/blob/main/src/libraries/StateLibrary.sol)。
- 未创建钱包、LP、交易或部署；未改节点服务/配置。
