# RH 新增原子机会：执行结果

**夜间续作进行中**：见末节；下方前七节保留首轮交付口径，夜间新增测试与证据以末节为准。

Run ID：`RH_INCREMENTAL_ATOMIC_ALPHA_V1_20261017`。交付日：2026-10-17（Asia/Shanghai）。分支：`codex/rh-incremental-atomic-20261017`。状态：**B 的单一市场适配器已完成真实 fork 和隔离观察；尚不具备实盘放行条件。** `broadcast=false`、`accepted_positive_EV=false`。

推荐推进 **B：Morpho 的 wwsNET 抵押品清算及同步退出**。实际写了执行器和测试，不是仅提出方案。在真实交易前状态中，新执行器从四种交易资产余额均为零开始，偿付 Morpho 后向固定 owner 支付 **667.911646 USDG**。这个数字是 **COUNTERFACTUAL 业务余额增量，未扣我方真实 Nitro 费用，不是已实现利润或可复制收益**。

没有主网部署、授权、签名、广播或链上写入；实际新增链上费用为零。没有 SSH、生产配置修改、服务操作、官方 feed 连接、付费服务、commit 或 push。Ohio 节点机及实盘机连接官方 feed 的禁令保持有效。家庭节点只使用 HTTP RPC，未使用或保存登录凭据。

## 1. 基线与隔离

用户给定的最新基线保留：Ohio az-2 自建节点；feed/日志差约 1–2 ms；热路径约 5 ms；现有 2–4 跳套利。**本轮没有独立认证这些当前性能数据，也没有以旧报告否定它们。**

本聊天目录和用户指明的 Claude 工作区 `/Users/bendu/work/mev-bot/.claude/worktrees/onchain-arbitrage-handoff-b099a4` 的 Git HEAD 均为 `24c2c21d7687629bc1215b8a3657c5dfd509d80f`。因此不能从该快照证明最新运行实现。另读取了 `mev-bot-artifacts/ops/node/NITRO_NODE_DEPLOY_RECORD_20261013_CN.md`：记录 Nitro `v3.12.1-70fa99a`，并有 10 月 14 日追平、`eth_syncing=false` 的历史验收；这也不代替今天的节点健康认证。

独立工作区：`/Users/bendu/.codex/worktrees/1225/rh-incremental-atomic`。只新增已批准的五个文件，不修改 Claude 工作区、现有路由热路径、签名器、发送器、EOA nonce 管理器或生产账本。当前生产 dispatcher/路由/账本绑定仍未确认，**没有宣称已接入现有实盘引擎**。合约的 `executionNonce` 仅用于回调会话标识，不是另一套交易 nonce 管理。

## 2. 五方向决策

| 方向 | 资金与原子闭合；利润来源 | 实际证据 | 决策与费用、时序边界 |
|---|---|---|---|
| A TokenJar | 支付 2,000 UNI，领取选中费用资产并退出；收益来自可售费用资产超过支付资源与成本。支付在领取之前，需原子取得 UNI。桥接销毁发生在释放之后，搜索者不必等 L1 领取。 | 官方种子在链有代码；7 完整 UTC 日 28 次 Released。最近样本同交易归集 315 个 V3 池、领取 19 种 ERC20，再卖出；但消耗执行器预存的 2,000 UNI。 | **WATCH**。Morpho UNI 余额为零；已检查 UNI/WETH 四个 V3 费率均无池；UNI/USDG 两池的活跃 liquidity 为零，仅有 90/85 wei UNI。所测资金路径不足，其他来源 UNKNOWN。没有把参考收入当零本金利润。 |
| B Morpho | Morpho 先交付抵押品；callback 内 `wwsNET.unwrap → wsNET unstake → NET/USDG V2`，随后 Morpho 拉取 USDG 债款；返回后检查并支付剩余 USDG。无需另套闪贷或跨交易等待。收益来自真实清算折价减去退出费用/冲击。 | 7 完整 UTC 日 58 个清算事件；原始窗口 66 事件、62 交易、11 市场。选中 wwsNET 市场，有真实解包交易和新执行器精确交易前 fork 成功。 | **READY_FOR_SHADOW，仅该市场**。已运行隔离观察；完整 Nitro 费用、订单可达位置和长期净收益 UNKNOWN，未达 tiny live 放行。 |
| C 覆盖补漏 | 仍是原有借款—路由—偿债的闭合价差；新触发只应发现原本遗漏的真实机会。 | 可见旧代码已经维护部分 Mint/Burn/ModifyLiquidity 状态，并拒绝未建模 hook；最新 2–4 跳实际覆盖及有金额依据的漏捕输入未取得。 | **UNKNOWN_DATA**。未虚构前三项损失，未改当前引擎。没有依据把旧快照的限制搬到当前系统。 |
| D 同步包装转换 | 买入份额后当笔退出；或作为 B 的抵押品变现腿。需市场买价、同步到账和全部还款闭合才有独立收益。 | 本次已经在真实 fork 证实 wwsNET→wsNET→NET 的同步退出；这些合约不能仅凭名称当作 ERC-4626，`asset()` 探测并未成功。 | **WATCH**。复用 B 的限定适配器；独立买入—赎回套利的买价、资金和净价差 UNKNOWN，未另写通用赎回框架。 |
| E UniswapX | 合法 callback 取得用户输入，兑换并满足全部 outputs 后才有余款；须逐单验证 nonce、独占/override、期限与费用。 | RH Reactor/Permit2 链上代码存在；旧 T009 有历史订单研究。本次两次离散 API 探测分别返回 1 条（limit=1）和 0 条（limit=50）。 | **WATCH**。这不是订单流分母；有效、合法可填、原子闭合、正净值数量均 UNKNOWN。未实现新 filler，未签承诺或申请 quoter。 |

该排序按真实证据调整：A 已完成核验与失败复现，**只对 B 新增执行适配器**，没有同时开发五套执行器。

## 3. 范围、来源与身份

冻结状态：RH 4663，块 `90245994`，hash `0x3034b18cfd38f9905408d4576815165c5ca69be99f8b961d111d5fc89fc1d2d8`，UTC `2026-10-16 17:10:35`。最后七个完整 UTC 日是 **10 月 9 日至 15 日**；10 月 16 日截至冻结时刻单列，不能把上海日期直接当 UTC 日。

原始扫描 `83245994..90245994`，起点 UTC `2026-10-08 10:32:17`。多出的 10 月 8 日单列排除。A 日计数（9→15日）：`3,2,2,4,5,7,5`；B：`1,16,18,2,3,11,7`。当天 A/B 各 3 事件。A 原始 nonce `1264..1299` 连续。B 的事件数不等于独立盈利机会数，更不等于我方可捕获次数。未执行全日改状态后的组合重放。

原始 RPC 参数、结果、时间、错误、收据、B call trace、11 市场参数表、逐事件债务/抵押品、源码、测试输出均保存在同目录 `evidence.json`。代码结果按 `method + params` 定位，未把 RPC 错误记为零。

| 对象 | 地址 / 标识 | 冻结状态说明 |
|---|---|---|
| TokenJar | `0x2aC03e14Cfe755426DaAEe0a4994184Ce81482F8` | codehash `0xb98789cad2fea7fdbd71e1ae01d0058f339f297cc65d661495a8158502e2b92f` |
| active Releaser | `0x7a8f74C2585F84c781F951B7f2FF21337D5b630b` | codehash `0xa6f9399399d31ce9395c3bbc221e1dce35c34f0d2eabdaf7f3d9b8d0e237b242`；nonce 1300；threshold `2000e18` |
| 支付 UNI | `0xf177d86a28b520e3e396e4f3b96cd8e72d7dabd8` | 18 decimals；Morpho 可直接闪借存量 0 |
| V3 收费适配器 / factory | `0x05C420bC4823e039AA4dA645eDde743486dAAA25` / `0x1f7d7550b1b028f7571e69a784071f0205fd2efa` | factory.owner 等于适配器；defaultFee `0x44`；一个真实池 slot0 也为 `0x44` |
| Morpho | `0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010` | codehash `0x753b54fdb48c87c9c1ba1dcc3a330faac1a401a3bd23b43104b7b92409ecb424` |
| 选中 market ID | `0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589` | USDG/wwsNET，LLTV `625000000000000000`；历史状态二分得到 first-present 块 `16676769`，创建 tx 尚未核实 |
| USDG | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 6 decimals；代理实现 `0x68184c449e1a8f34fa18d289737129fd27b66f8f`；代理与实现 codehash 已保存 |
| wwsNET / wsNET / NET | `0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea` / `0xb773ec2c326b7f98a5a83fc098825492f020a4c7` / `0xca9c78dd337a67f6e0077f65f5e9218719d30edf` | decimals 分别 18 / 9 / 9；代码指纹保存在 evidence |
| unstake / V2 出口 | `0xb078cc304a0b264c5f3680dc0488954accd02e87` / `0x59f95461e68e0c77605299791e1449f175165b54` | 出口 token0=USDG、token1=NET；factory/getPair 匹配；实际到账后计转账税 |

A 官方源码固定在 [Uniswap protocol-fees `0c071d1`](https://github.com/Uniswap/protocol-fees/tree/0c071d199dc32556365c78e03ec3f4d09b9fbf37)，支付错误按其 [Solmate 固定版本](https://github.com/transmissions11/solmate/blob/e5e0ed64c75e74974151780884e59071d026d84e/src/utils/SafeTransferLib.sol#L60) 精确匹配。B 的结算顺序对照 [Morpho `9cf6d5b`](https://github.com/morpho-org/morpho-blue/blob/9cf6d5b844625ba108e36d1cf911f5d2faf7c136/src/Morpho.sol) 并以真实 trace/fork 核对。**源码 pin 不等于已完成所有部署字节码的编译等价验证**。其余对象的部署块、暂停/权限升级全量核验尚未完成，不据此放行。

E 当前 [官方 FAQ](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq) 写的是 **4 RPS**，与附件编写时 6 RPS 不同；本次没有压测限流。[部署页](https://developers.uniswap.org/docs/liquidity/uniswapx/deployments) 的 Reactor `0x000000007A1C8e570011EeDF86A2A35593013cBA`、Permit2 已读代码并保存 hash。旧 T009 报告记载 53 个 API 唯一订单、54 Fill、52 匹配；原始 raw_slices 当前 hash 与旧报告引用不一致，因此这些数值仅作旧报告背景，不能宣称本轮重算通过。旧报告 `fill_block-decay_start_block<=0` 也不能全部解释为独占期，必须拆分 `<0/=0/>0`。

## 4. 可复现案例与账本

**A 参考案例**：[交易 `0xc9f658…52614`](https://robin.etherscan.io/tx/0xc9f65818e346e74e80f30ad8350c8f63e1c60ca0b0c315c9443ed40054f52614)，块 `90163823`，index 7。执行器 UNI 的块前/块末余额由家庭 archive 状态读数证实为 `2732408985411032350881 → 732408985411032350881`，减少 `2000e18`；收据同样记录此付款。转出 `6030343273975048165` wei WETH，gas `324477995094000` wei ETH，交易 value=0。UNI 获取成本未闭合，净利润 UNKNOWN。

Jar 已存 UNI、实际 WETH `0x0bd7…ad73`、实际 USDG、USDe 在冻结块所测余额为零；**未归集费不是零**，`0x52e65b…971ca` 的 protocolFees 有正数，原始双 uint128 保存于证据。这只是一个池的当前样本，未冒充全部可归集量。早期同名 token registry 地址仅作未验证种子，最终账本按收据和市场合约取得的真实地址核算。

A 真实状态 fork 从确定无 UNI、无原生余额、无 allowance 的 caller 调用：当前 nonce 精确得到 `Error("TRANSFER_FROM_FAILED")`；旧 nonce 得到 `InvalidNonce()`。未修改协议状态或给 TokenJar 注资。最初采用的 `0x…bEEF` 因原链已有 ETH 被检查拒绝，失败记录保留。此测试证明支付和竞争 nonce 门槛，不证明所有资金渠道都不存在。

**B 参考案例**：[交易 `0x782646…f996`](https://robin.etherscan.io/tx/0x782646499fb194fc6b80ec8d90d11c08d479153aec297478b170765facd4f996)，块 `83906333`，hash `0x5fc02d486e25e28c099759c2f65a8e3d96635436fcf5162375de7f4b6cb37a48`，index 1，UTC `2026-10-09 05:20:00`。借款人 `0x4085da9f593034720d12bec6f37fe6b2c21860b7`，偿还 shares `3013891260581158`。参考调用包含两次失败小额尝试，均被保留在 trace；没有只保留成功内部调用。

| 流程 / 成本 | 新执行器精确交易前 fork，全部整数最小单位 | 解释 |
|---|---:|---|
| 初始 USDG / wwsNET / wsNET / NET | 全部 0 | 没有自有交易本金或预存余额兜底 |
| 收到 wwsNET | 4566180628707237312 | 18 decimals |
| unwrap 收到 wsNET，再 unstake 收 NET | 19719905993 | 两者 9 decimals，真实同步到账 |
| NET 转入 V2 的实际到账 | 18733910694 | 差额 986995299 是转账税，已计入实际退出 |
| V2 得到 USDG | 3844869298 | 使用实际池到账量；997/1000 与参考 V2 交易输出整数吻合，fork 接受 |
| Morpho 实际扣款 | 3176957652 | 在 liquidate 返回前支付完成 |
| 固定 owner 实际收到 USDG | **667911646** | 6 decimals；四资产在执行器最终均为 0；allowance 清零 |
| 本地执行 gas 计量 | 869045 | 含测试包围读数，不是 Nitro 主网 gas 回执或最终费用 |
| 桥 / 消息 value | 0 | 此适配器无跨链步骤，非 payable，不附原生 value |
| 我方完整原生费用 / USDG 换算 | **UNKNOWN** | 未把参考 gas 或本地 gas 冒充我方主网回执 |
| 新增运行成本 / 共用基础设施总账 | **UNKNOWN** | 未读取最新账单，不沿用旧金额或重复扣整份节点成本 |
| 我方费用后净利润 | **UNKNOWN** | 不能写成已赚 667.911646 USDG |

参考执行器使用 V4+V2 分流，业务转出 `798145643` 单位 USDG，实际收据 gas `23014542636000` wei ETH。我方最小版本仅走已验证 V2，业务增量更低；没有重写现有通用路由来追平参考执行。税、LP 费、冲击已体现在实际到账里，不再二次扣减。收据费用使用 `gasUsed × effectiveGasPrice`，不另加一份已包含的 L1 费。

**我方位置仍未证明**：前块末 `83906332` 的实际 fork 返回 `position is healthy`；精确参考交易前位置闭合；包含赢家后的块末又不可执行。这个状态依赖窗口不能用 5 ms 本地计算、公共区块时间戳或发送 ACK 推导成我方可达。没有我方 PIT 首见与发送位置证据，不计算胜率或日收益，也不年化这一个案例。

## 5. 实现、验证及实际 shadow

五个文件：

- `tools/rh_incremental_probe.py`：默认禁用联网；只读 RPC 白名单、请求/响应/超时预算；A snapshot、receipt、fork-negative；B 单仓位 morpho-shadow；内置自测。
- `contracts/RhMorphoWwsNetExecutor.sol`：固定 RH 市场和退出路径、immutable owner、协议身份与 runtime 指纹、会话 callback、零交易资产基线、实际税后输入、精确偿债及固定 owner 到账核对。
- `tests/rh_incremental/RhMorphoWwsNetExecutor.t.sol`：合成负例与真实 fork 分开。真实套件不 etch、deal、改 oracle 或预注资。
- `reports/rh_incremental_20261017/evidence.json`：源材料、机器可读账本、所有保留的失败、代码 hash、编译模板指纹和测试输出。
- 本报告。

最终验证：**Python 19/19 通过；Solidity 17/17 通过、零跳过**（13 个合成测试，4 个真实 fork 测试，其中前块测试是明确记录失败的时序诊断，不算成功闭合）。真实主案例成功测试直接断言闭合，未用 catch 把失败包装为成功。验证了利润不足、竞争完成、伪造/重复/篡改 callback、无会话、非 owner、错误链、预存四资产、未扣债款、支付失败和支付税回滚。未安装依赖；使用已有 solc 0.8.26 与 forge 1.7.1。未跑与本次独立 Solidity/Python 文件无关的全仓 Rust 套件。

shadow 使用 Morpho 本身的 `eth_call liquidate` 处理计息、舍入和健康判断，只把精确 `position is healthy` 错误认定为健康；其他失败保留 NEEDS_FORK/UNKNOWN。零 oracle、市场参数变化和预存债务资产拒绝。不用近似 LTV 做真钱判断。

实际单仓位前向观察 **61.85 秒、3 次**，均 NO_DEBT，块时间戳至读取完成约 0.79–1.42 秒，不能视为交易传播精确延迟。随后固定块 `90268533` 对最近 Borrow 事件的 **136 个地址**作 **85.86 秒**一致状态检查：**106 健康、30 无债务、0 待复现候选**，计数 1,466 个只读 RPC 请求。该集合来自 `83245994..90245994` 的 586 个 Borrow 事件；**不是完整历史仓位索引**，更早未触及的活跃仓位可能遗漏。完整历史和早期分段日志读取均超时，缺口保留。报告没有把零候选写成策略永久无效。

所有观察程序与 fork 已结束，未创建后台服务。公共 RPC 保持至少 4 秒间隔；显式 `--lan-node` 仅允许字面 RFC1918 IPv4，单并发、最小 0.05 秒间隔、每实例最多 100 请求、上游 15 秒超时和 2 MiB 响应上限。本机检查时 10 CPU、load 约 3.26、空闲盘约 45.7 GiB；重型任务未放入线上节点。没有新 feed 连接，网页及 fork 不进入热路径。

## 6. 复现、启动与停用

在独立工作区执行；将已授权家庭 HTTP RPC 放入当前 shell 的 `RH_RESEARCH_RPC` 环境变量，文件中不保存地址或凭据。

```bash
cd /Users/bendu/.codex/worktrees/1225/rh-incremental-atomic
python3 -B tools/rh_incremental_probe.py selftest
python3 -B tools/rh_incremental_probe.py snapshot                  # DISABLED，零请求
python3 -B tools/rh_incremental_probe.py fork-negative --enabled --lan-node \
  --rpc-env RH_RESEARCH_RPC --block 90245994 \
  --expected-hash 0x3034b18cfd38f9905408d4576815165c5ca69be99f8b961d111d5fc89fc1d2d8
python3 -B tools/rh_incremental_probe.py receipt --enabled --lan-node \
  --rpc-env RH_RESEARCH_RPC \
  --tx-hash 0xc9f65818e346e74e80f30ad8350c8f63e1c60ca0b0c315c9443ed40054f52614
python3 -B tools/rh_incremental_probe.py morpho-shadow --enabled --lan-node \
  --rpc-env RH_RESEARCH_RPC --borrower 0x4085da9f593034720d12bec6f37fe6b2c21860b7
```

真实 Solidity 复现命令（每个真实测试独立进程，避免 Foundry 1.7.1 fork 上下文复用；仅本地 fork）：

```bash
python3 -B - <<'PY'
import os, pathlib, subprocess, tempfile
root = pathlib.Path.cwd()
with tempfile.TemporaryDirectory(prefix='rh-fork-') as d:
    env = dict(os.environ, FOUNDRY_TEST=str(root/'tests/rh_incremental'))
    base = ['forge','test','--root',d,
        '--contracts',str(root/'contracts/RhMorphoWwsNetExecutor.sol'),
        '--out',d+'/out','--cache-path',d+'/cache',
        '--use','/Users/bendu/.local/bin/solc','--offline','--no-storage-caching',
        '--threads','1','-vvvv']
    for name in ['test_realAlreadyLiquidatedOrHealthyFails',
                 'test_realProfitMinimumOrUnderlyingFailureRollsBack',
                 'test_realZeroAssetsClosurePaysOwner',
                 'test_realPreviousBlockReachabilityDiagnostic',
                 'test_realTimeOnlyReachabilityDiagnostic']:
        subprocess.run(base + ['--match-test', name], env=env, check=True)
PY
```

缺少 `RH_RESEARCH_RPC` 时，真实 fork 测试会明确 SKIP，不能当作通过。本次最终运行零跳过且精确交易前模式成功；preblock fallback 若出现，事件会说明遗漏 prefix，不能冒充精确交易前状态。

停用：不传 `--enabled` 即零联网；单次观察自行退出；用户自行循环时用 Ctrl-C。没有生产 feature flag 被打开。回滚只移除本轮五个新增文件或弃用本分支；不重置 Claude 文件，不改生产配置，不删除共享缓存。

## 7. 剩余上线条件与可审阅实盘方案

当前允许继续隔离 shadow，**不允许广播**。下列条件尚未完成：

1. 绑定真正当前的 2–4 跳代码、路由/dispatcher、账本及已有发送/nonce 接口；以独立开关提交候选，外部 I/O 不进入热路径。此次没有实现这一步，也未通过旧快照盲接。
2. 补齐选中市场自创建以来的 Borrow/仓位索引，前向记录触发首见、状态 hash、可清算量与到达位置。使用获准的现有数据转发，遵守 Ohio/实盘机官方 feed 禁令。
3. 对新执行器做 Nitro 原生 gas/数据费用校验、同币种可执行成本换算、暂停/权限/异常 token 与代理升级门禁；当前只冻结 proxy runtime 不能捕捉 USDG 实现升级。还需新代码独立审查。
4. 补充不同金额、健康门槛穿越、暂停/权限改变及多个真实窗口，不把一个案例的机制成功外推成稳定 EV。当前严格零余额策略会因外部 dust 导致拒绝，生产前需明确恢复方式，不能通过使用预存余额兜底解决。
5. 取得**覆盖本 B 策略**的部署、钱包、授权和 tiny live 明确批准。owner 钱包及部署后 runtime codehash 尚未指定，模板 hash 见 `B_build`，不可把本地测试合约地址当主网地址。

建议审阅范围限定 RH 4663、上述单一 market 与四资产/固定出口。首窗至多 1 次尝试、并发 1、60 秒；可讨论 `0.0001 ETH` 的单次 gas 损失硬上限，**该值只是待 Nitro 估算验证的提案，部署费用另列，超过上限不启动**。无 bridge/value 预算。`minProfit` 应按当时 gas 费用上界的保守 USDG 兑换成本、滑点/模型误差和失败成本设置，至少保留 1 最小单位的正余量；测试中的 `minProfit=1` 仅证明业务闭合，绝不能直接作为生产门槛。

停止条件：状态/代码/代理实现漂移、oracle 异常、清算已被抢占、退出或偿债失败、实际费用超过批准上限、余额/账本不一致，或新增观察影响主线。退出只停止新增模块，不停止现有套利或节点。全部费用及项目基础设施总账未闭合前，结果继续保留 `net_profit=UNKNOWN`、`accepted_positive_EV=false`。


## 8. 夜间续作状态（2026-10-17 上海时间）

用户已继续授权 B 的夜间只读取证、数据演算与 shadow；无实盘授权。运行截止为 **10:15**。专用采集 PID **24605**，仅本任务的临时防空闲睡眠进程 PID **24606**；其限制随采集进程或截止时间解除，不修改系统电源设置。自动跟进 `rh-b` 每小时 15 分检查本聊天的新证据，无有意义变化保持安静。

历史全范围大查询的超时已找到可行替代：按 10 万块分段，实际约 2 秒/段。已完成两段真实试跑和断点验收，连续扫描从市场创建块 16676769 开始；完整索引尚在推进，不提前写成已补齐。之后对所有历史借款地址（含已清零）做 census，并增量扫描 Borrow 与前向 shadow。资源上限为累计 250,000 次 RPC、证据 256 MiB、0.25 秒最小间隔、合计单并发、上游 10 秒超时；连续错误、状态/代码问题、负载过高或截止触发保存/暂停/停止。状态、已覆盖区间与实际请求计数以 evidence.overnight_b 为准。

### 新取得的费用与反事实证据

111 的实际版本为 Nitro v3.12.1。实测支持 eth_call/eth_estimateGas 的 code、gas-only 原生余额、时间/块号 overrides。模拟只在空地址置入已填 immutable 的新执行器 runtime，不改 Morpho、token、pool、oracle 存储，不签名，不形成主网部署。其 parent-state/time-only 参数与 exact fork 的现金输出逐案核对。

- 代表案例：Nitro **总 gas 估计 927,330**；使用对应块的 native price，执行费估计 `18594821160000 wei ETH`。NodeInterface parent component 为 0，不重复加一份 L1 费。
- 使用真实 WETH/USDG V3 池的精确输出只读报价，执行费折算 **46,370 raw USDG = 0.046370 USDG**。另将 `0.0001 ETH` 的费用上限折算为 0.249365 USDG。
- 单独估算新执行器部署：3,089,061 gas、`61941851172000 wei ETH`，折算 **0.154462 USDG**；这只是创建交易的估费，没有部署。
- 因而代表案例的模拟业务余额 667.911646 USDG，扣估算执行费及一次部署费后为 **667.710814 USDG**。它仍不是我方利润；自己的到达位置、后续状态变化、失败频率、运行成本和共用项目账单尚未闭合。

已对 **38 个历史样本逐个独立 Forge 进程**复验，38 个机械闭合；与相同输出的 Nitro 估费、真实费用换币报价配对后，**36 个估算执行费后为正、2 个为负**。样本涉及 18 个不同借款人，有重复部分清算；不能将 36/38 当作胜率，也不能把有状态冲突的反事实相加成组合收益。完整逐行费用、负例、退出值与上下文保存于 `B_isolated_historical_cases`、`B_historical_fee_scenarios`。

发现并隔离了 Foundry 1.7.1 同进程 tx-hash fork 与 parent fork 的环境复用问题：混合 batch 的结论已拒绝；其原始失败输出保留。以每测试/每case独立进程复验为准，exit 0 但没有发现测试的尝试也不算通过。夜间采集脚本新增边界测试后，离线 selftest **27 项通过**。

可达性有新线索：独立进程中，前块原时刻确实健康；同一前块状态只推进到真实下一块的时间，就能得到相同 667.911646 USDG 业务输出。该例存在可研究的时间依赖，不必凭空假设先改价格或插入一笔业务交易。仍需证明能提前取得必要状态、预测门槛并在竞争者前到达；当前继续保持 `own_arrival_proven=false`、`accepted_positive_EV=false`。

费用解释参照 [Arbitrum 官方估费说明](https://developer.arbitrum.io/arbitrum-essentials/how-to-estimate-gas) 和 [Nitro NodeInterface 实现](https://github.com/OffchainLabs/nitro/blob/v3.12.1/execution/nodeinterface/node_interface.go)：gasEstimateComponents 内部不会继承外层 code override，因此本次未用它冒充未部署合约的总费用；总费用来自直接 eth_estimateGas，parent component 单列核对。

启动/续断点命令：`python3 -B tools/rh_incremental_probe.py overnight-b --enabled --lan-node --rpc-env RH_RESEARCH_RPC --evidence reports/rh_incremental_20261017/evidence.json --until-utc 2026-10-17T02:15:00Z`。先查现存 PID 身份，不可重复启动。停止只针对本任务，将 `overnight_b.stop_requested` 设为 true（用 script.update_evidence 原子更新），或核验 PID 后发送 SIGTERM；不会操作现有套利服务。PID 数字过期后不可直接复用。


### 03:25 左右阶段验收：历史索引闭合，dust 候选拒绝

已经独立核对 737 个连续成功区间，完整覆盖创建块 `16676769` 至冻结块 `90295809`，取得 **5,027 条 Borrow 事件、791 个历史借款地址**，去重与 onBehalf 集合一致，零跳段。创建事件在单块查询中找到，创建交易为 `0x15eb19d2b9ad9946b2da2ab89532c362ae9091b29c80db30d5c971242f380349`。此前“历史索引未补齐”的缺口在这个固定范围已经解决；其后的增量和全部仓位 census 仍在运行。

初始 census 出现一个 NEEDS_FORK 项：`0x316731dced1da84a57686c7541b60da76e150b7c`，573,130 borrow shares。经共享只读代理、独立 Forge 进程复验，本实现对应偿付 **1 个 USDG 最小单位**，Morpho 实际交付抵押品却舍入为 **0**，执行器按 `EmptyCollateral()` 回滚；owner 余额不变，零实际交易。它已标记 `REJECTED_DUST_NO_ATOMIC_EXIT`，不能计作正机会或纸面收益。

此项来自冻结头的初始 census，发现时间晚于状态时间；不是实时抢在赢家前的观测。后续按 observation_id 与仓位状态复验，不因同一借款人曾为 dust 就永久忽略其未来新仓位。慢速全仓位扫描本身不能证明 index 1 的可达性。
