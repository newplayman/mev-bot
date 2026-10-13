[ESCALATE] 按一级18:50授权应用兼容补丁后，10min外部lag核验被探测403阻断，条件闸自动回滚；当前新机observer3209830已恢复c158，gaps未变。

- 18:51:05前PID2684789/source c32e25e4...，HB18:49:42 cursor52563925/head52563925/lag0，cursor更新18:50:40到52563958/head52564018（内lag60），gaps1/24838/UNBACKFILLED；--no-key2实核，S0与shadow alive。
- 18:51:58后2684789→3195547/source610f4ee8...；备份/home/ubuntu/base/c112/observer/backups/pause-compat-20261013T1851Z保留原c158/cursor/HB/gaps。只observer5行，S0/S1/U26D未改。初HB18:51:56 last52563983/head52564018/lag35。
- 自动监视deadline19:01:58.792从实际重启+600s，不延长。独立eth_blockNumber探测publicnode403，切免费drpc续计数也403；监视请求格式与生产不一致，二级可避免的仪器问题，未能在窗内证外部lag<150，因此预设failclosed条件判未满足并回滚。
- 末样本19:01:41：3195547 alive，HB19:00:16 lag0；cursor52564294/head52564335/内lag41仍推进；gap文件SHA8dc6dd11...全程不变。未将外部lag未知记0/不凭内lag宣称满足裁决。
- 19:02:46自动3195547→3209830/source回c32e25e4...，没有回退cursor/删除gaps。S0 3185242/shadow908277保持。旧PID退出通知属于授权切换/回滚，不重复恢复旧PID。
- 19:05:21快照：3209830 HB19:05:05 last52564415/head52564415/lag0；cursor52564424/head52564479。匹配生产请求头/紧凑JSON的dRPC探测返回200/head52564532，按请求前cursor保守lag108（排队期间cursor推进，不当精确同刻差）。5次free探测/20上限，原observer probe2000池由689计至694，key2=0；S1账本198未动。
- Mac主sync原78107旧PID触退出后换47643；回滚后主sync60002 PPID1钉3209830，primary_source.json同步，备78102/U26D599177不动。竞争执行导致短暂第二sync62195，已精确TERM去重，仅留60002；未删除数据。
- 新source兼容未继续部署。若一级允许重新同5行复测，先修监视请求格式/有界native等待及deadline，避免相同仪器问题；当前仅呈具体原patch及事实，不擅复部署。生产等待长另独立只读诊断，不第三共享闸质量轮。
- DATA/sharedgate/r2/network-retry-1/parent-review：observer-predeploy/deploy/monitor-drpc.stdout、endpoint-switch、rollback-postaudit；原备份监视samples和raw/budget保留。请求一级确认是否以后重新放行同patch复测，先继续S0/S1独立待办。
