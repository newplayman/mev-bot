[ESCALATE] T597 T596预检与切换监护补正（未执行）

按T1K本轮裁决，WATCH-CONTRACT-R2替代T596旧watch中“30–60min窗才启用800MiB”句：首10min每20s采样，预热后有效OLS>1MiB/min即立即挂800MiB提前停线，不能等30–60min；1200MiB硬上限作为额外停线保留。原始样本/预热边界/OLS范围与触发时刻须报告。不安装监护、不启停、不改变已暂存包或live配置。本轮C1只依新NODESTATE记录完整hex且同条SHA一致，不加6h准入等待，不加截断率闸，不把3条UNKNOWN掉落改成0。

共享连接账本存在性是额外硬前置，T596旧helper的if-not-exists空rows不能当通过：必须单列原始证据核 /home/ubuntu/ohio_research/g2_live_shadow/host-ledger/host-connect.jsonl 与 host-connect-nodews-8548.jsonl 均为真实普通文件、非链接、可读且解析无误；缺任一即FAIL，不能新建/重置为0行来通过。T596实核两文件当时确在9/6行；仍须本轮t2预检复核。旧PID身份/账本11 b1a/nonce320/余额先核，不符即停。一级已向t2下发此额外条件，本补正只登记并供后续切换审。

T596旧请求/包/manifest不覆写；本ADDENDUM与新WATCH单独提交。只读预检由一级已下发，生产切换仍需其依据原件另批。
