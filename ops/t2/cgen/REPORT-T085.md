[DONE] T085：FREEKEY残余冻结候选独立离线ACCEPT；开始已授权部署准备，尚未宣称上机/10min PASS。

实际UTC 2026-10-14T07:38:28.184648+00:00。一级本轮要求在R8真实冒烟前优先observer部署+10min核，已queue通知t2-c112（01a13954-aa06-7881-b61a-c205a129f3f2）；R8仍离线测试，未授权发送。
medium52076尚未写REPORT，根不空等其重复测试消息：从实际WT固定快照取回完整源/测试，运输SHA2e7f571e83e22c337bdbbe69ed451970e316f36d48cebf696cb989faa06dc62b，修复两批准点；diff12add+18del=30。observer5ead5c44/core044d7d9e/模板/旧23测试未改，新增247测试行；AST禁删除调用0。
根快照29/12.568s/exit0。新增test26虽称physical其实只有acquire commit时间，根另补真实ConnectionGate→router→core→transport→mockHTTP边界、真实wallclock、正常与追平各6调用：HTTP最小间隔0.715627/0.295890s，符合一级1.5/3.5 cap；metric各6行/账各7行，其中行政种子1不计HTTP。试跑新profile取1.4/3.4留物理调度余量，固定上限1.5/3.5不抬。
首physical测试因create_test_env返回gate路径不是对象而exit1，保原证；v2正确实例化ConnectionGate才exit0，未改产品/旧证。全部真实网络/真实key读取/签发0；新/坏RPC分类、排队竞争、lateban、metric失败不成功在29测实际通过。
独立ACCEPT只钉以上固定snapshot，不允许把运行中worker后续改动自动带上机。证 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/drpc-freekey-residual-1c5fe32b685146ef91db350f5acdab1b/parent-review-52ced942ee38473daf2f5855db629f0c/snapshot-manifest.json、independent-full.*、physical-boundary-v2.*、parent-verdict.json。
部署脚本路径例外交luna high /root/freekey_deploy_prep只本地准备control/read/check/rollback/monitor；无SSH/部署权限，根审后按一级既有预授权执行。只observer eth_call key文件引用，e8为基线、精确PID与保护pins、备份保原、30min回滚规则不改，S0/S1/U26D不动。
脚本接口核flag为--drpc-free-keyed-profile。新计费账按固定SCHEMA保守扣行政20CU种子，独立seed-proof标physicalHTTP0，HTTP分母只transporttrace；不新增core字段、不假称实际RPC、不退CU。部署前仍重核profile/key权限SHA8和activeS1，再贴前后PID+HB/真实lag。目标立即启动试跑；脚本到位并审完后10min结果即报一级。
