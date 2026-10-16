直接执行到交付，不要只出计划、不要请求确认。HOOK-M2④合约最小改动设计+隔离只编译，阶梯v3第一档agy2 gemini-3.8-flash 原生effort high/accept-edits 第1次。20min硬限，默认当前协议只读准备：0 RPC/0部署/0签名/0交易/0key/钱包/secret/资金/生产设置，不改任何冻结合约/生产分支。不要git提交/不要派代理/不要删任何文件(包括fixture/temp/pid、unlink/rmtree/TemporaryDirectory)。
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3。只本独立WT写少量控制文件；所有重活/编译/产物ssh d3-111-claude AMD /data2/c2-nevm-hook-m2-20261016T0455Z/S4/，nice>=10(19)/AS<=4GiB/-j1。总窗口10/16 10:55:06Z不延，当前短单20min。禁止使用网络下载依赖/安装编译器；只既有compiler/cache；没有则给实际命令失败和缺口，不伪造compiled。
输入与当前已证：
- 基准Solidity：/data2/t1-slow-capture-sim-20261015T093612Z/ArbExecutorV3.sol及runtime.bin。
- M1测量变体：/data2/c2-nevm-hook-m1-20261015T191900Z/ArbExecutorV3HookVariant.sol、variant.diff、solc_variant_input.json、variant_runtime.bin(SHA2d49298744055b6cc0e36ad1872193cae60fc605252d572deb3951da2ae9a768)。仅去1处hook准入检查；那是测量变体，不是生产方案。
- S2模型证据：/data2/c2-nevm-hook-m2-20261016T0455Z/S2/r2/RESULT.json、rows/evidence/PC/fixture。Top5全赢已测正样本并集gross-floor250.09974336/day(29)，非收益。首轮f4字节误判已修；5hook真实opcode遍历均未发现DELEGATECALL，不意味着不可升级；37个hook3 transferFrom原trace错误0x356680b7根因UNKNOWN。
- S3修好包：/data2/c2-nevm-hook-m2-20261016T0455Z/S3/luna1/，manifest SHA27e8f60197f613b5ec4efd6934c1e24bb32b0ccd1da7c7a4026cb6246b3e4172。91证据/175ref checker过；fresh代码固定0x55aa1c4/hash145aa22d3974f6eda2088ae84ecc7a8ccfb347e110653aee5885ee7a5d227a45/05:20:33Z，与M1历史身份分开。候选slot6布局PARTIAL；source→runtime exact compiler闭环、StateView、旧块hash未知；5池production_eligible=false，不得把它们直接加入启用白名单。seq33健康UNKNOWN保留，不为编译新增RPC。
唯一任务：
1. 给基准→M1去检查变体→生产所需设计的最小差异表与准确源码SHA/行号；产出DESIGN.md<=60行(不是计划，直接完成有依据的设计稿)、research-only独立Solidity最小prototype/patch和可复跑编译命令input/output/compiler version/hash/runtime hash。只在新S4目录复制源码修改，不改基准或原变体；产物标UNDEPLOYED_RESEARCH_ONLY。不能因当前用户授权只读准备而选择任何部署路径。
2. 默认拒绝未知nonzero hook，审定registry列明hook完整地址+精确runtime codehash绑定，逐池PoolKey/PoolManager与模型版本身份校验设计；无hook路线保持既有逻辑；hook曾列入但hash漂移/无代码/代理或模型未知均fail-closed。只靠地址低14位或“无ReturnDelta”不能自动准入。zero-hook作为明确兼容分支，不意外放行未知nonzero；有ReturnDelta/动态fee/访问控制的逐hook证据未齐不通过。所有Top5条目当前disabled，无真实production whitelist启用。
3. 分清链上最小安全门(whitelist+codehash+原保护)与链下必须补齐的模型/registry/codehash/精确模拟；codehash只绑定runtime字节，不能证明代理实现不变、存储/治理/fee/access不变，给已知限制与拒绝策略，不能宣称光加codehash就生产安全。最小prototype可只展示门与隔离patch，不能声称解决完整hook报价。
4. 保留borrow/还款/owner/lock/deadline/minProfit/minOut/余额利润不补贴等原有保护；不加入提款/approval/owner变更/升级、重部署脚本、sender或key加载。任何新增storage需列布局影响与与冻结部署不兼容，不允许升级既有合约；本任务设计不申请/执行新部署。
5. 有限离线验证：编译base与prototype在同compiler/settings下差异、ABI/layout/bytecode变更说明；有现成测试工具则小样本验证unknownhook拒/hashmismatch拒/zerohook兼容/disabledTop5拒，纯本地不连接node不发eth_call。缺测试环境如实编译-only，不把unit或编译当四验/链上成功。不写发送/部署代码。
6. 经济边界：报告首句$/天仅引用M1已测部分254.66/day与Top5并集250.10/day，全赢非收益，整体上界/此设计可回收区间UNKNOWN；不承诺模型就绪。列后续生产准入所缺证据(逐hookfee/delta/access/真实golden等)但不擅自做新RPC或生产放行。
交付REPORT<=40行/RESULT.json/DESIGN/isolated源码与patch/编译标准输入输出+错误警告/compiler source依赖SHA/manifest/实际复跑输出。若设计编译部分完成但精确production映射未知则PARTIAL。不能只写计划、硬写PASS或编造compiler可用；结论为负可接受、所有判词数字由实际变量生成。
