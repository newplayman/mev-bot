# T341 G2影子v2首次非作者独审报告
审核模型: gemini-3.8-flash (PID: 18227, effort: high) | 作者: claude-3-5-sonnet (一级派发)
审核裁决: REJECT_PRE_DEPLOYMENT_PENDING_BLOCKERS | 资金放行裁决: DO_NOT_RELEASE_FUNDS (阻断项数: 3)

## 1. 交付物与哈希核验
- 候选ROOT: MANIFEST SHA `3d5dcfcd0319135aa5149c4a9f60613c6038e5aae7f8f7f09f1aae53209b76c8` (850文件，实测一致，差值0)
- 原语runtime: SHA `6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14` (0改动)
- ARM交付包: `deliver/g2-live-shadow-pkg-aarch64-v3-20261016T0245Z` SHA256SUMS SHA `1a254cd61baaf8768e5f1ce2a2a449c959c55d3d28a1c48b242366e17bf8d159`
- ARM二进制: `bin/g2-live-shadow` 6,918,856B SHA `78a2b46daede6fbc47cdf658b164ab42bed9676a0a996dd1d68d95bbdc7c662f`，静态aarch64 (未在AMD运行，性能标UNKNOWN待root预检)
- 交付脚本违规扫描: 扫描bin/*.sh命中0条rm/unlink/remove/rmtree/replace；进程查询仅限ps -o pid=/comm= -p $pid

## 2. 独立抽核原始 req/resp (4条)
1. eth_getCode (id:4): 状态89679510，地址0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe，字节数14231B，SHA `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`
2. eth_chainId (id:1): 响应0x1237 (链ID 4663)
3. eth_syncing (id:2): 响应false (无同步滞后)
4. eth_getBlockByNumber (id:3): latest baseFeePerGas 0x1367c60 (20,348,000 wei)

## 3. 核心分项审计数值
### A calldatagate
- ABI selector: `ac832dd5` (keccak256签名匹配，0差值)；调用生产编码器`encode_exec_arb_n`
- V2 poolKey: `abi.encode(uint24 feeBps)`，严格要求v2_fee_table.toml整bps且已验证，未验证/除不尽拒(None)；V3 poolKey空
- 4条旧would-send重算: 全部0/4通过 (净利分别为 -4.39e12, -4.54e12, -4.56e12, -3.37e12 wei，均<=0拒，旧4全作废)
- 阻断缺陷: `--max-block-slack` CLI参数无上界校验，`block + slack`使用普通加法存在整数溢出风险

### B runtime/gas
- 冻结版测试缺口: 候选71单测仅覆盖solc重编字节码(18174170...)+mock池，缺链上部署运行时(adc63869...)测试
- 审查独跑REVM实测: 运行实际部署adc63869，V3->V2实测gas=259,410 (下界337,233)，毛利20,850,469,809,652,856 wei (与报价0差值)；旧空key拒；minProfit超额拒
- 阻断缺陷: 冻结候选交付产物未将实际部署runtime测试打入自动化回归套件

### C 取证线程/RPC扩面
- 白名单: 10个方法精确切片匹配(含eth_getBlockReceipts)，禁止前缀通配与eth_send/debug批；仅限172.31.20.134:8547/9642与回环，未审批外连0
- 取证有界性: 每运行上限40次；DIFF根因原件无状态如实记NOT_DETERMINED，未伪造0DIFF
- 阻断缺陷: 取证文件输出`dir.join(format('{}.json', req.block))`采用fs::write覆盖写入，重试同块时无法防覆写

### D 原语/状态性能
- 二分迭代: SEARCH_ITERS=24 (原48->24)，硬上限800us超时防护
- A/B mock冷读优化: 总批次20955->4172 (-80.09%)，探针运行25155->4083 (-83.77%)，冷事件批次p50 69->15 (-78.26%)
- 实盘冷占比: 实盘28179事件冷占比98.2%，作者如实确认靠缓存无法达标<20%，未虚报已达标

## 4. 审查裁决与阻断项清单
总裁决: REJECT_PRE_DEPLOYMENT_PENDING_BLOCKERS (资金操作: DO_NOT_RELEASE_FUNDS)
1. [Blocker A] CLI参数 `--max-block-slack` 缺上界约束，需限制 slack <= 64 且使用 saturating_add 防溢出。
2. [Blocker B] 候选包自动化单测必须集成实际部署字节码 (adc63869...) 回归测试，消除重编替身差距。
3. [Blocker C] 取证文件写入需改为 append-only 或带有时间戳/序列号的独立唯一路径，避免同块重试覆盖已有原证。
起跑禁令: 本次审包审数未放行资金，严禁下达实盘启动指令，待作者修复上述3项并经root预检后向一级汇报。
