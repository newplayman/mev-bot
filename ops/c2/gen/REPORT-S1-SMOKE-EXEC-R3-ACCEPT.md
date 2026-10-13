[ESCALATE] S1-R3首轮本地94测试通过但实反例REJECT；RPC0/250，真实闸未知，第二轮接续而非停等。
UTC 2026-10-13T14:21:38.170650+00:00。70083/71178已退出，exit-code.txt0仅代表worker退出，不代表预飞PASS；没有AUTH-DRAFT、签名/广播。
初轮source sender blobf0567119c7852bf24e3f19baeb79682853481464/SHA0af12aecdf3ccc16d6387ce5cefc6e4431c2c39d69c7bfe60123e63e96aded74；test blobe92fc67278198f70442456a66572c6ab31f77571/SHA1be7bd6c8e704c9c3676f43c870a21f9cd5f1a5ef8f1dc6110847aa6f6e845a3。原patch/manifest保留，不合ART。
二级独立sender+prelaunch94/15.523s/OK（C112_FOUNDRY_OUT指实际forge-out，持久外置fixture不cleanup）。第一次未指定artifact目录出现22ERROR，纠正环境路径后同source通过，不把环境错归源码错。
二级实反例parent-review/counterchecks.json：共享闸暂停used1/PRE1/UPDATE0；expected_limit10000且无profile可reserve成功。新250绑定与审计完整不达。
二级实反例receipt-fee-countercheck.json：模拟已发生fee$0.50，breakertrue但fees不存在/prior_spend0；超限必须记账再止机，不能遗漏实际成本。源码pending15块起算signal_block而非sendhead，需分别钉等待/确认深度。
远端只读实核stage http-budget.json limit250/profileS1-SMOKE-EXEC-R3-20261013T1352Z/used0，initial/finalSHA一致ada94b78…；无PRE/UPDATE/raw并非审计通过，而是没有真实HTTP。旧100预算未重置。
新机/usr/bin/python3=3.14.4，pip/venv可用、rlp/eth_abi/eth_account/eth_utils缺失；已查c112/c112-s1/home/base常规venv均无。可在既有授权stage独立venv补依赖，未要求新增授权/生产安装。
production cfgSHA95628b0c7512412c2b77b43386a330371532b44d77e60e05e226451c53f6c756、livefalse/$4、contract一致；attempts/fees/results均缺失，未当0；owner/codehash/nonce/余额/健康selector/L1费用均UNKNOWN。
initialproof只能由真实链上部署/nonce+公开owner/只读进程与账本实际语义证据建立，hash非空本身不证明账本基线。publicnode单receipt已知403不再白烧；method-aware drpc优先/回退要同账。
R3第二轮89439 codex gpt-6-luna high（发送代码例外），仍同独立WT，deadline16Z；两轮后部分收口不第三轮。新spec含暂存独立依赖/三实反例/250profile/prelaunch同pool/15sendhead/ledgerCLI与真实只读全预飞；不签发、不写生产初始化。
证据DATA /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-exec-r3-20261013：manifest/technical_gates/production_snapshot/stage_import/http-budget.initial/final、change.patch；parent-review/tests-artifact-pinned.log及两个countercheckJSON。第二轮DATA/r2，不覆盖首轮raw。
