[ESCALATE] S1-SMOKE-R6最高优先已交：配置仅work_dir一行/代码15pin不动，独立luna ACCEPT+冻结sender 0RPC加载自检PASS；新config ad9aeec2/16manifest70ddc7ff授权原文待一级终审/用户重贴。

实际UTC 2026-10-14T04:20:31.930937+00:00。先只读盘点R3 work路径（04:11:07Z）：目录不存在，无文件、STOP/熔断/哨兵/round/initial_state_proof；实际0个需复制（并非忽略停止状态）。应用前再次assert旧work仍不存在，若出现即停重新盘点，未建/写/移/删R3目录。
新R5 work=/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/work，用exist_okFalse新建0700空目录；copy STOP/熔断/哨兵=0由原目录不存在实证。生产global LIVE_STOP_BASE路径保持，应用时.existsFalse；不把路径保留说成停止文件存在，任何后续STOP仍阻发送，未移除STOP。
远端stage config仅work_dir改变，原cfg14764b914fcaf55dce2a9f3f733fea80b0ec96b8a2636ad727f69454cb0a645c→ad9aeec2f27d5be30cbab1a809f550f898f515afd03f21bedcb8c1f30e0d43b7。原cfg和r5-frozen原字节保在stage/r6-evidence-s1-smoke-r6-prep-afa7280b8932430ebe68e5bf3e8a8d97/，原R5 manifest字节保e09b2545，因cfg版本变化旧R5授权不能续用。
新r6-frozen.json SHA70ddc7ffbaa9c46bb403d323dd2c1549c13531b450264e48208570a91b41b2a6，远端16/16实际文件核吻合，除cfg15pin原样：sender479aeede…3369a10/prelaunchab04a6d3…616d50a/registry588bb46c代码/依赖/proof原样，livefalse/chain8453/gas200000/费用/selector/目标/nonce规则不改。
全文config diff（唯一两行增删，R5→R6）：
```diff
-  "work_dir": "/home/ubuntu/base/c112/staging/s1-smoke-r3-20261013/work"
+  "work_dir": "/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/work"
```
独立codex luna high /root/r6_config_independent_review实算4SHA/16项manifest+cfg语义 ACCEPT，≤30行报；其只能词法核远端路径，根另在新机用冻结sender真实validate_smoke_rpc_storage+Sender(cfg)构造/派生写路径核真实resolve，work与R3/R5预算json/HTTPledger/raw各互不嵌套。生产账读取production_ledger_read_path仍/home/ubuntu/base/c112-s1，与initial_state_proof既有语义相符，未迁移或假写proof。
离线加载自检v3 PASS：实际Sender constructor accountNone/environ空，不load_key/enforce/send；另smoke_modeTrue无当轮批准flag反例正确在key前拒。audit禁止socket/秘密keyopen/regular写/删除/任意子进程，只精确许可stdlib file -b realPython二进制架构只读检测1次及/dev/null，不放通其它命令，dependency环境无变更；原v1/v2因架构探测audit拦住FAIL如实保。0RPC/0keyopen/0ledgerwrite，新work空目录/预算SHA前后完全相同。
R5预算仍73/300/余227、reserved_signing None，SHA5f93478f9158cc52d471b3d818becc0ff39582868d6d7e15844e52325307f2b8；不链上预飞、不额外73请求，签前刷新由用户当轮授权后t2-c112自己走原82硬闸。R6未签/未广播/未启sender，不复用原R5授权。
新授权文ops/c2/gen/S1-SMOKE-R6-USER-AUTH-TEXT.md，轮次S1-SMOKE-R6-20261014T0418Z，窗口自用户贴出起至2026-10-14T23:59Z。R5正文diff只roundID/newcfg+manifestpin和路径/workdir/必要验证语义，资金≤3笔/每筆最坏≤.03/合计<.10/健康早退/全部STOP/确认15块/R5原RPCledger/禁key2付费原样；≥1真实最小上链尚缺，勿称冒烟完成。
证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-r6-prep-afa7280b8932430ebe68e5bf3e8a8d97/inventory-readonly.json、apply-r6.stdout/exit、config-full.diff、stage_config旧/新、r5/r6-frozen、independent-review-luna.md、offline-selfcheck-v1(v1文件无v后缀)/v2/v3.py及stdoutstderr exit、r5-r6-auth-body.diff、round-id.json；所有原证留存，无真钱权限扩展。
下一T078继续PAID-MIN已退出验+DRPC-FREEKEY离线模式与24h方案（key/一级准前不部署）；observer HB high也已退待核，不空等。
