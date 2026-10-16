[NEED-APPROVAL] 只准备，不执行文件探针或stage；无新RPC。

1. 先Tier1批准文件/进程只读核：已知T578 writer1985455，旧accounting精确路径，共享lock/carry/proof。仅研究锁LOCK_SH/O_RDONLY|O_NOFOLLOW，缺失不创建，不把缺失当空。既有carry哈希/尾行不代表完整hash-chain验收，须后续用冻结collector.read_carry只读验完整链；collector不导入未审代码。
2. 确认旧已知writer已退出、该scope所有权与其它legacy writer由T1K/T2核清。只见PID不存在/文件稳定不能证明所有未知writer已停；不得据此伪造INACTIVE。当前不能生成approved=true的审批或停写证明。
3. 旧T578冻结accounting预期531942dc…af57/6282/5659/3571161，若远端更新或shared carry前移，保留最新证据并上报；不重置/倒退，不重跑已成功14。snapshot捕获是时点，不构成未来运行期互斥保证。
4. shared lock/carry若存在须锁内核完整hash-chain、累加失败、所有attempt已闭合、无partial；若任一缺失需单列首次初始化许可，不能靠stage自动建研究账本。当前stage仅collector+原27request+index共29文件，完全不建shared scope目录/lock/carry/proof/approval。
5. stage argv在EXACT-ARGV-PROPOSAL内逐字固定；只未来一级批准后由指定操作者执行。remote base已存在则拒绝且保全，不覆盖不换名重试、不删除；只解析已钉tar/每件SHA/regular members后O_EXCL写新0700目录。stage不运行preflight/--run。之后还需共享carry/旧writer/独审/一级边界与明确run批准。
6. read-only快照可能遇锁忙/文件缺失，应保存事实STOP，不为了得到PASS新造proof；诊断最多32逻辑/5rps/累计25k/16MiB与256MiB仍不变，仅家庭节点，无Ohio fallback。当前0SSH/0RPC/0远程写/0生产操作。
