[DONE] C3 user-only lifecycle CLI 离线交付（C3仍NOT_READY）
时间：2026-10-09 10:21 UTC；worktree wt-liq-l1-c3 / branch liq/l1-c3；冻结 SHA 12bd54a290256aa2c513e1a4a6182293d1affe3d，git status clean。
变更：bot/liq_wsnet/operator_cli.py、tests/test_liq_wsnet_operator_cli.py；提交只含两项新增文件。
命令层提供 plan 命令（输出部署creation+constructor、各executor原生ETH充值、启动、只读recover的一行模板）、start、recover、rehearse-anvil；以链4663和冻结artifact/runtime pin为准。
start 强制LIQ_LIVE_RUNTIME_ACK、外部Level-1记录SHA、C1/C2记录及真实pool/measurement pin；官方RPC适配器、按pending nonce预检、executor key仅在用户runtime从file reference读取、chronyc原始System-time/leap状态每次采样并将raw SHA写journal、25秒预签与LIVE_STOP复查。
receipt走原operator canonical block/hash+confirmation检查；未知/reorg仅持久UNKNOWN并恢复查询、不重签重发。旧 cli --real 拒绝仍在 cli.py:279-285。
本机Anvil --silent --host 127.0.0.1 --chain-id 4663 rehearsal部署真实initcode，owner/executor/runtime读回通过，原生ETH充值receipt及余额差额通过；Anvil临时账户stdout无私钥，公共RPC/send=0。原始输出 hash：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-c3-operator-cli-anvil-final.stdout SHA256=2416daca48b66523ff99b46c14c2d85449ae2a8678504451a1edd53fbc946db4。
命令模板从synthetic fixture生成，含示例假地址及0.01 ETH，仅测试，不可用于用户链。commands stdout SHA256=36e5ac4a73e9c6bf4eb450c0dccf64a4e319a44eb4ff8d9e37ddb607d675254a。
定向测试：pytest -q tests/test_liq_wsnet_operator_cli.py tests/test_liq_wsnet_plan.py tests/test_liq_wsnet_operator.py tests/test_liq_wsnet_operator_rpc.py → 28 passed；stdout SHA256=66cf5d92b91282dadbf9ad9fd20b0cde436d85089f6ec1c64b5836d3952445cc。
缺失runtime ack下start实测NOT_READY且无网络/广播，输出SHA256=dcdf6b75b23c044eb0647d05992cd131e83a7a8b677e751833f069c593ad1082；旧--real拒绝实测exit=2且未打开key，stdout SHA256=06520faa56d08a607ddd01461cbe35366f644438887f23e5434ef24ad445c50d。
未完成/不判READY：部署与充值生成的是Cast发送草稿，尚无生命周期专用授权签名器；用户须等待Level-1审阅后自行处理。尚无可信RH pool pin、C2实际链路证据；BlockRazor仍UNKNOWN/disabled；运行manifest未加入jump≤4与drift≤15分类限额（当前K是每event attempts，不能代替分类额度）。实际gas首日校准/real USD和所有真实交易发送均未执行。
网络RPC=0、SSH=0、用户key读取=0、真钱广播=0；Anvil仅127.0.0.1临时链。
