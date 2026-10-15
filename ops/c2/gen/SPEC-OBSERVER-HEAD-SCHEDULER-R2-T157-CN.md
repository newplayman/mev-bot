unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时mkdtemp(dir=OUT)，禁自动清理。证据open x/新scratch，每case唯一状态目录。
T157 第二最终质量轮，agy gemini-3.8-flash-high（重要任务直接high+首质量失败）。CWD /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-scheduler-code-_un250uw/worktree，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-scheduler-r2-code-g7pczv6c。基线598906f1d171c8a8e9f9a0f57569c64b97406521，source fa3bbd2b16a3132f453d258fd4fa97ca0176d892d94e62e8dc6ac53fd10ee207，先核clean。允许只observer source与tests/test_observer_head_scheduler.py，paid计费闸/限额/端点/钥匙配置不改。0网络/SSH/RPC/key/sign/send/生产/feed，不后台，TMP/pycache仅OUT。12min，先实际META，必须先落代码/原测，再写报告。
独立原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-scheduler-independent-60g13rxb/ROOT-ACCEPT-COUNTERS.json、probe.py/RESULT，前三实际caller反例已root接受，必须修：
1. catchup_to_head last_head_read_time<=0不得无RPC置当前时间；没有成功读取则保UNKNOWN/0，失败HB不得假age0。
2. run startup poll_head(force=True)失败后取消裸RPC fallback，不得stop_requested/EndpointPaused/预算耗尽后第二attempt；写真实HB/停止原因安全退出，不改gate暂停语义、不重复尝试被pause端点。
3. poll_head拒zero/负数/畸形/相对已有head回退，不更新head成功时间，max(old,new)不能掩盖退回；时钟非有限/未来/回退不能假success，保持原头失鲜判据；same head是真实有效请求可保原语义，不擅加N>old要求。
同一候选真实caller正反测试：旧noRPC假时间->新未知、旧启动2attempt->新最多1/stop、0/回退拒+正常等高/推进成功、RPC慢5秒/一般失败/429/预算/stop0attempt，记录实际head调用与虚拟耗时/处理块/HB age/stale。每case独立mkdtemp避免上次cursor污染，不能以非paid路径结论替paid路径。用真实源class/run/catchup，底层gate mock，严禁手写run等价假PASS。安全计数从hook实际递增，成功网络必须0，不写死metadata充证。原9安全集合适当扩展，前台原始stdout/exit保留。
成本必须撤回假PASS：48refresh与100slot0无sourcecap，完整daily request公式须来自实际source，包括43200 blocks基础MC3、每次bootstrap验证MC3、每清算块fetchETHprice slot0次数、重试/receipt free与paid分支/启动20块额外。slot0若每清算块1次则变量L<=43200，极值别写100；重试变量R/方法caps需列清。1.9M CU/$0.57硬帽不等需求；最坏组合超标或余额未知则BLOCKED_COST，不能为通过改paygate/丢事件/调阈值/私加cap。允许给下一步把slot0并入既有MC3的只读设计建议，但本轮不扩大代码改动。receipt免费路由仅按真实source证明，不把drpc公共fallback自动算paid/keyed或反之。
先修安全，再交REPORT<=40行/RESULT/新commit+parent+sourceSHA/status/diff/前台测试stdout+exit/成本公式与明确UNKNOWN。作者不得叫独立，全cost未过不能准入；原3blocks/6s/30s与S1 source/R5/24都不动。独立high另派，不部署。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
