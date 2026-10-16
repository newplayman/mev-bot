# T343 T338历史状态与append-only第二轮末次非作者独审报告

作者模型：gpt-6-luna (PID=99692)；复核模型：gemini-3.8-flash (PID=25242，独立审查=True，轮次=2)。
核心裁决：组件状态=ACCEPT；完整状态=NOT_READY；生产放行闸门=BLOCKED。
负向准则说明：结论为负是可接受、甚至预期的结果，不要粉饰；本次裁决由 quote=0/37 生成。

## 1. 37池状态与退化档核查
- 37全量母体指标：state-data=4/37 (差值=-33)，quote=0/37 (差值=-37)。
- 关键组件状态：adapter=0/37，tax=0/37，amount-window=0/37。
- 退化档报告：v3_window样本量n=4低于门槛5，显式标注DEGENERATE，已排除出汇总，母体分母完整保持37不变。
- V2手续费：6条getter raw已核，unit=UNKNOWN，模拟diff=UNKNOWN (未抄旧4.039e18)。
- 剩余未知PoolKey：精确存在11个 (见out/unknown_v4_keys.json)，未补齐不可作为全状态放行。

## 2. V4布局与13组样本精确核实
- 部署源码状态：StateLibrary线上部署字节码源SHA=UNKNOWN；window.rs SHA=9f70ab1c...仅为研究代码。
- 13组布局样本：Row 2 (pool 0x24107d15) 与收据Swap事件匹配，流动性plus3=48658395184442944 (diff=0)。
- 金额边界状态：Row 2在N-1槽与N块内txIndex=53 (logIndex=62)间未重放块内前缀，margin=[-1, -119554]，判定FAIL。
- 其余12组样本：收据取自同高度跨池Swap交易 (CROSS_POOL_SWAP_SAME_BLOCK)，非目标池Swap，属证据不足而非错槽或池不存在。
- Bitmap与Ticks覆盖率：0/13缺失；采集脚本原始退出码rc=3 (NameError: pool_rows)，13组落盘后summarize rc=0已原样记录。

## 3. 追加采集器与离线测试验证
- 离线测试复跑：tests/test_append_only_collector.py 8项测试在独立目录复跑通过，失败数=0，returncode=0。
- 网络阻断：connect-only阻断有效且保持socket类定义，未破坏ssl导入。
- 采集安全规范：127.0.0.1:8547直连，无重定向/代理，硬限16MiB/64MiB/256logical全部合规。
- Checkpoint自然反例：对半写截断与坏SHA均有效failclosed回退；序号跳跃 (seq 1->5) 与重复commit (同seq 5多块) 存在自然反例未failclosed。
- AST扫描：工具与测试代码禁止删除调用数=0，T333安全违规 (open(..., w)) 在新collector已彻底替换为O_CREAT|O_EXCL。

## 4. 原始RPC抽核与产物指纹
- 新原始RPC独立抽核：4条 (slot3行9/11，receipt行27/29)，req/resp SHA与id双向匹配率=100% (4/4，diff=0)。
- 候选MANIFEST校验：53个核心文件全核对0差，root hash=ad9f1685e53c97da3290cf8167f767f1c7b6df94dd40439937bafdf0d52493c9 完全一致。
- 命令执行记录：所有实际命令stdout/stderr/returncode如实记入command-events.jsonl，无finally改写。

结论汇总：Append-only组件与离线工具验收通过 (ACCEPT)；V4状态与全局报价状态尚未就绪 (NOT_READY)；维持生产拦截 (BLOCKED)。
