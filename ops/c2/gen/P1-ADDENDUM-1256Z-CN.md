[DONE] P1验收补充：每poll心跳+84KB真实408分包

## 一级12:56Z补充（仍属在跑P1第二轮，不开第三轮）
- 一级实测U26D：12:48HB、12:54cursor继续推进/lag572；drpc免费eth_call约84KB出现408，导致约20min才写HB与fresh_watch误报。这是一级实测，二级旧9请求小单call诊断不能否定它。
- 必须每个poll循环都写heartbeat，包含真实head/lag与head获取时间；正常、head读取失败、408分包失败、429暂停、budget停止、GraphQL刷新失败均写。不要仍用if time-last_hb>=10s去限制每poll HB；hourly_summary可独立保留节流。推荐poll起点/结束finally统一HB，长单RPC和catchup仍须bounded返回，不以HB更新伪造处理进展或fresh。
- 408用真正ConnectionGate._post_keepalive路径的约84KB aggregate3输入测试：返回408后必须看见后续更小payload，保留blockTag/原结果顺序与全部市场；不让cause被ALL_RPC_ENDPOINTS_EXHAUSTED抹掉，不以直接mock rpc_call='408'替代真实路径；两端共享原host限速/429暂停/key2禁不变。
- 增加实际run(max_duration) mock至少多个poll，时间<10s也每轮HB，有新head/head失败/408/停止；raw记录HB数量、head/lag、last_success处理进展与状态。源码两轮不足仍部分接受，不第三轮。
- 这是新增验收硬项；二级核当前run仍有10s gate，不能因此提前PASS。若三级交付遗漏everypoll，三级停止后由二级<=30行小修补无条件HB并做必要入口复跑，留修改来源，不改仍在写的三级源码。
