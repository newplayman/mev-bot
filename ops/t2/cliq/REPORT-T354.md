[ESCALATE] T354：v3已部署新唯一目录，起跑前预检原件齐，尚未启动

2026-10-16T04:02:47.234319+00:00。已验T350→T353。实盘机ubuntu@18.188.1.151；新目录/home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z，base/bin/config/runs/logs/preflight全部0700属主1000，无符号链接；旧STOP与R4未改。共享主机账本/home/ubuntu/ohio_research/g2_live_shadow/host-ledger原目录沿用只读核，未换新预算账、未获取锁。
包89d56725/bin ce33e21a，六SHA两端逐项全同；原语6562f431。新active conf SHAb74c686e0e14817e25632d02d150a9a99a8cbd217c4f0ab6b2a7bc9ab92995b7，仅example追加明确G2_NODESTATE=1和READ_MODE=all，无fakeflag/无secret。运行命令原件PREPARED-START-COMMAND.json，tmux只PREPARED未执行。
实机uname aarch64/2CPU；初检available3,101,600KiB、磁盘11,566,469,120B、load1m0.21875；R4已知1665321存活(仅safe ps)，旧2031668已退且原STOP存在。9642 ESTABLISHED/SYN-SENT0；共享账本无permanent_stop。未探测/连接8548和9642。
自家8547一次batch3logical，syncing=false/chain0x1237/最新头age1.085s/RTT3.922ms；原reqresp含id/SHA完整留存。未读node私目录，不做官方feed/第三方RPC。
实机冻结ARM经env-i跑strace --help rc0；网络socket/connect/bind/listen等0，key open0，原help/stdout/stderr/strace已拷回证据。不是性能达标证明，只是ARM入口与不触key/网的预检。
正式启动将按PREPARED原argv，合成key、0提交、自家9642一条+8548 newHeads一条(只正式测量时打开)，not probe；与现2池宇宙无全网would/天代表性。起跑后按原阈值监护，先10min报导入时差/逐段RTT/暖冷/DIFF/计数/资源，异常仅停本run不重启。此刻尚未启动，待一级核起跑前原件。
证据 ops/c2/liq/t354-v3-prestart-20261016T035837Z/；controller /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/v3-prestart-20261016T035837Z。初次默认SSH身份与错误既有身份认证失败只作0feed网络尝试，随后用既往T311 aws-rh.pem路径引用成功，未读任何key内容。
