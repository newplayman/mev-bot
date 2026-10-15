[DONE] T299 两独审原件验收：跨块离线通过；K1仅raw与续采安全通过

- intake ops/c2/liq/t299-independent-intake-20261015T231614Z。T296 review e7b24a57，41清单SHA无差；四新唯一路径release复现exit0，原先四次路径失败exit1保留不隐去。
- root按72tx事件复算O1池21/0、O2池231/0；基线1候选，tamper47/drop47为0，naive错候选4059560410389被拦0wouldsend。
- 仅6块/1路线池状态与负例ACCEPT，不冒全系统/K1盈利/真实网络；ArbOS275差、文件首触18ms、父46完整header缺口保留。空账户引用纠正：firstseen48tx10/51tx17，一级核其前块47/50，补proof取消。
- 独审模型PID按派单63026/64088，review中的63696/69469为报告生成子进程，不借作模型PID。
- T297 review00158193，原r1/r2 mock15/16+raw验证实际exit0；输入/raw/r2源/包装SHA核同。ROOT接受5392raw与r2限时续采安全，不作零税/可执行注册。
- r1旧税方向复用冻结不注册；状态39pool complete0。r2新方向仅上下文，不得冒全局token无税或换caller可执行。
- 后续T300启动同冻结r2，17min/家庭≤5rps/健康两次正常恢复；0签发/0官方feed。

- 根解析更正原件ROOT-CORRECTED-SEARCH-COUNTS.json：初版ROOT-INTAKE的search/candidate计数误读嵌套，作废该字段；新逐事件carried解析为基线3搜/1候选，tamper2/0，drop1/0，naive1/1且wouldsend0。重要口径：48tx9/50tx15报价状态为Unknown(输入缺/overflow)，不能写成已证无盈利；47逐块独立比较NA，与B逐wei同是另项证据。

- 远端根复核候选100产物+6源全部SHA同；r2 actual PID3955511已起，见T300。ROOT-REMOTE-SHA-AND-RUN-STATUS.json保留原命令返回。
