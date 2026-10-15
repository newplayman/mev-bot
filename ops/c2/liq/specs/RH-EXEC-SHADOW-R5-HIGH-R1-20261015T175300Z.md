unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建；产物只追加到新路径；禁止宽 ps/args/cmdline/environ 查询，仅已知 PID 安全字段；禁止读取任何密钥/secrets。测试临时目录用 tempfile.mkdtemp()，只建不删。

任务：T231，一级2026-10-15T17:47Z要求实现R5，只读研究升级，gemini-3.8-flash-high，18min工程短单。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-exec-shadow-r5-high-r1-20261015T175431Z；唯一可写 OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-exec-shadow-r5-high-r1-20261015T175431Z/evidence-20261015T175431Z。原件全部只读。不得修改AGENTS、发真钱、写发送器/签名器/nonce代码，不碰生产锁账/STOP/LIVE/feed，不启动或停止R4，不SSH、不联网、不真实RPC；测试必须socket阻断。交付后由二级验收、一级独立抽核，再另做真实只读pilot。本轮不是生产部署。

输入（绝对路径，均只读）：
- R4完整冻结包 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/exec-r4-root-20261015T171100Z/package，manifest be2843b876ab9edbfeed50ba2183610ee7cdb2535497628526755bdadc35a8a2，42项；可复制到OUT新路径再改，不能污染原包。
- 普查快/慢已分类源快照 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r5-dispatch-20261015T175100Z/inputs，manifest-v2.json SHA 2bef5611d0a4059c581e7b02fbadccd4b52afd02bc94f0f489f41f0c5214ecad。slow/final_rows.json=150记录/9 EXECUTABLE，slow/stageB_runall.json 与R4模板；fast/stage3.jsonl=353记录/60 EXECUTABLE（已有普查分类，不代表全市场已分类）；fast/selected-requests.jsonl包含实际模拟calldata与来源，fast/resp/有312原响应且SHA已根核。fast/pkg/stage3.py、slow/pkg/stageB2.py只供阅读构造ABI，禁止执行历史联网脚本。
- R4首阳性真实录制 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/r4-first-positive-three-blocks-20261015T174500Z（N=89403692成功、后3块回滚）。这是只读离线fixture，不准说新实时机会。
- 合约/EOA/PM/runtime/事件ABI沿R4，部署合约0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe；gross只取该合约正确ArbExecutedN事件，值是WETH wei。

必须实现：
1. registry builder遍历全部输入，只取cls==EXECUTABLE，显式剔HOOK/NC/NWQ/UNKNOWN。不能只复制原9行；从请求原件恢复真实ABI腿，按有序(protocol,pool/PoolKey,tokens,direction,fee/hook)规范摘要去重。ETH/WETH边界只能按已部署合约规则归一。提供人口流水账：源行数/EXEC数/成功还原数/去重路线数/拒绝清单与原因/SHA，不能把未分类或缺raw说成全量。slow优先；补现有fast分类EXEC是扩大路线来源，不授予快线发送资格。模板不可夹带stateOverride到生产模拟；runtime/owner等按R4核。
2. 当前块N金额寻优：用同N实际池状态/借款容量界定有效区间（V2 reserves，V3 slot0/liquidity，V4已建模状态有来源才用；缺则UNKNOWN并说明）。粗扫≥5个不同正金额、随后在最好区间细化/二分，记录界、每个探点、毛利与边际改善、收敛/放弃原因。历史金额仅可作起始提示，不能固定3倍数冒充寻优；不能假设多池利润单峰而漏报局部峰。借款容量不明不得伪造；寻优预算/迭代数/收益不足/回滚须有限停止。
3. 批量模拟必须独立同起始块状态：推荐JSON-RPC batch中每个请求为独立eth_simulateV1({blockStateCalls:[{calls:[ONE_CALL]}],validation:false},N)。同blockStateCalls.calls的多call会共享交易后态，不能当独立金额/路线对比；多个blockStateCalls顺序演进也不能当独立。若原生实现不能隔离，采用上述独立RPC batch并写实，不声称原生call并行隔离。id乱序/缺项/重复/错误响应全部逐项绑定，错项UNKNOWN不可借用邻项。批大小/响应8MiB/总1GiB/逻辑请求全局≤20rps（不是HTTP包数）/超时都有闸。
4. 每候选：2e13初始minProfit模拟→同N精确calldata estimateGas→ceil(est*1.3)*3*baseFee+2e13 floor→重编码最终minProfit再同N成功且gross≥floor。不得用simulate gasUsed替代RH含L1 estimateGas。寻优只从真实事件算毛利，不从历史report抄。最终候选必须精确绑定最终calldata+amount+N+hash，所有raw append-only+SHA。
5. 保持--follow/--deadline-s/只读endpoint白名单（Ohio172.31.20.134:8547与测试loopback）/syncing=false/head age≤30s/STOP自有路径/无send方法；不动其他进程。节点不健康暂停；程序请求、记录、缓存受限。跨多块/超时扫描标partial/STALE不冒当前数据。
6. sender schema v1保持R4字段兼容；新增搜索与来源证据。slack按同规范路线+可执行金额、连续真实块盈利证明跟踪，漏块/回滚/UNKNOWN断链；sampling gap不能推出slack≥2。输出observed span与proven contiguous分开；incomplete字段如实UNKNOWN。REVERT/UNKNOWN/below_floor分计。当前阳性可输出slack0但不得暗示慢线可发。

验收测试（真实stdout/stderr/exit，网络全阻断）：原124适用项回归；≥3条独立真实路线从source raw还原、manifest SHA与ABI重编码一致；金额最优点随fake当前池状态变动而变，非历史金额；容量缺失UNKNOWN；batch逆序/缺项/重复id/独立状态、先一条成功后失败污染拒例；正利润但below_floor；最终精确calldata失败；slack连续/跳块/UNKNOWN重置；节点落后、STOP、总字节与逻辑rate；历史fixture禁止would-send。测试生成的synthetic结果不可当经济实证。

交付：可运行R5包+builder+tests；source manifest(完整SHA/大小)+原始测试输出/exit+相对R4 diff（禁止删除旧文件）+人口coverage.json+至少3路线raw来源映射+运行README(≤30行，先pilot300s后follow的精确命令，不自动运行)。说明真实线上试验PENDING；不够完成如实部分交付，不用stub/写死结论假交。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
