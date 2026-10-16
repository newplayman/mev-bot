[DONE] T628 仅完成 T1K manager 纠错与 SSH 参数收口；所有远程操作仍未执行

新 OUT 仅写在本目录。bootstrap 相对 T624 的源码差异只有固定 systemctl show argv 增加 --user；LF 校验仍按 0a，未改。独立固定 argv 逐元素比较，system manager not-found/inactive 与 user manager active 的 mock 反例经过真实 CLI 路径，锁前和锁内均拒绝且没有 proof/genesis；锁内观察保留。反例是本地模拟，不是实际 systemd 查询。

SSH proposal 为 -T -o BatchMode=yes -o ConnectionAttempts=1 -o ConnectTimeout=10 d3-111-claude，stdin 仅是运输 tar。运输包只含两个 helper 与研究 payload tar；远端校验所有成员后才在新 0700 目录用 O_EXCL/0600 落盘。stage helper 字节与 T624 相同；研究 tar 保持 29 成员和原 SHA，collector a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32 未变。

20 项离线回归、py_compile、proposal printer 均 rc=0。测试 stdout/stderr/rc 和所有旧失败轮次在本 OUT 留存；测试 socket APIs 被封锁，SSH/RPC/远程写入/监听计数为 0。未生成 proof/genesis 或 approved=true 文件，未读写 /data2。

最终 SHA：bootstrap cd7c71c869a0a9b11d7c282baa984e472a27d25c8f4d8fc1eca4e23c68ff9472；stage e6211c9a323aae7fe7b7bee3459f505b60cf9b46f923012232651735c7f621d3；研究 payload tar ba10bf7ee3be188ceadae293400ee5c5594ff5c85411ca95188a1bb90a58c10b；三成员运输包 878786725564985ffff0b10ce98f1a944e975d51c6e27b0235aabc9cc781f01a。成员/输入来源/候选 transport、stage、bootstrap、preflight、run argv 见本目录 ARCHIVE-CHECKS.json、INPUT-SOURCES.json、FUTURE-ARGV.json、FINAL-SHA256.json。待 T1K 末审；本轮不触发后续审批或执行。
