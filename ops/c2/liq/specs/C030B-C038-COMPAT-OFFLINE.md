unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# 已接受C030B与C038候选接口离线兼容核验（只验，不第三轮返修）
三级agy gemini-3.8-flash-medium，首次medium；截止08:30Z。只问：已接受d092f3a0 consumer/离线controller演练能否兼容当前C038候选？
工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c030b-c038-compat-20261013，分支liq/c030b-c038-compat-20261013，base d092f3a0。只在此运行。
交付 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c030b-c038-compat-20261013；C038-source-snapshot.json为二级复制的7个既有代码文件SHA。它们是未提交候选的只读输入，不是授权，不得stage/commit/改写。生产及主分支不改。
先核source-snapshot的全部SHA；controller应10e53bff67810c09a6c21a5c9c63c7060c15c76d2efe4e81d3a66cb5da17aab5，manifest应c4dde8960400d26da6c3a50508f56b0d91fde99de592d463a4970531c1a75d39。
必读仅feedhub/{hub_trigger_source.py,c030b_rehearse.py,C030B-candidate.json}及test_c030b_hub_trigger.py，controller有关rehearse/source接口，REPORT-C030B-FINAL.md可从主工作树读取。不得通读仓库。
运行现有纯离线test_c030b_hub_trigger.py全部35项及test_c030_feed_hub.py相关回归；所有网络、readRPC、鉴权、key/sign/send仅原测试已明确的阻断mock。若当前C038新闸缺夹具即如实FAIL/UNKNOWN，禁止为过测试改资金路径/降低闸/伪造PASS。
保持原consumer/backend、approved runtime、candidate不改。这是兼容核验和合入准备，不是第三轮代码返修；若不兼容，把最短实际复现、具体file:line和是否仅pin/夹具差异列出，不自行修复。
不能运行--execute/--activate/真feed/SSH/外部RPC，不读秘密/钱包/认证内容，不签发，不生产启动，不改AGENTS，不能git add整个worktree、不删除/reset/forcepush。
Mac仅本项小pytest单进程<300MB，TMPDIR保持外置；先写PROGRESS.txt。Do NOT use run_in_background/background shells/subagents。
交REPORT-C030B-C038-COMPAT.md<=30行，含7/7输入SHA、git status、实际命令与退出码/测试名、签发阻断证据、确定可兼容范围及UNKNOWN；日志全放交付目录。可交部分真实失败，不把草稿当完成。
