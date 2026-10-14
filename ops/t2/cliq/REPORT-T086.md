[ESCALATE] T086 CREATE最终sameSHA真实只读失败：普通跨块，不是已证reorg
时间：2026-10-14T21:59:54.373223+00:00；67518已退出，根先扫描交付脚本删除calls0、核106/106 SHA/bytes及14个raw response size/id，未根复跑，不凭退出通过。
交付：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-create-qual-fresh-independent-readonly-20261014T213915Z/review-20261014T213915Z；DELIVERY-MANIFEST 106项SHAeb404ede918fe58dbd5b3a32b4f39242af5649143b6ad7c56252030fdd0ab0db；本地/发送机28文件8da7/d6c/f683同SHA原件齐，原20unit stdout/exit0、8反例有JSON。
实际发送机stage rh-create-qual-fresh-readonly-20261014T213915Z-6b7cf477；本阶段14/14 logical RPC用尽，响应54366B+请求59638B=114004B，耗12.44s；全部HTTP200/JSON无error，旧48/48与smoke16/16不重置。
实际prepare N88698303/BF22166000/nonce318=pending318/balance1868235102377195/estimate3204112/limit4165346/maxFee66498000/C276987178308000wei，CREATEcap余23012821692000/nativefloor余1191247924069195；PM24009B/正确SHA，预算数据通过。
签前fresh6reads76.963234ms<300ms：firstN88698383/BF22158000→final latestN88698384/BF22160000，deltaN+1；nonce/pending318相等、balance与estimate同N，但最后查询tag是latest而非原N。
源code fresh_snapshot line77–78要求最新head仍等N/hash/BF，因正常出块delta+1即BLOCKED:FRESH_HEADER_CHANGED_OR_HASH_UNKNOWN，实际stdout/exit2，不能称full readonly PASS或sameNreorg。
请求一级裁：是否保留当前“head必须不动”闸，或改用原N canonical hash复核+现取BF/nonce保护并保留真实300ms/wei上限；CREATE窄R2已两轮部分冻结，二级不自行放宽/第三轮改资金代码，也不以“网络平稳”掩盖出块事件。
正式qualification仍trustroot/独立+一级review链未配；早退/ARB阶段未齐；T035 BLOCKED，R2封版/已贴窗口保持，不催t2执行。
根证/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/m4-g1-competitor-block-fixture-20261014T215634Z/root-readonly-stage-audit.json，源/原request/response全在交付remote-out，实际0key/sign/send/生产lock/ledger写。
下一独立关键早退sender已交原部署作者resume76302，只code/mock/RPC0、不改冻结CREATE，截止22:11:20Z；同N NI新家庭数据组件76488首SSL EOF/grpc2无deliver已同档agy79503重派，先核旧stage已用额，不重置未知4预算。
67518旧CHECK已复核，不再重复派读；目前M4新人口78463/早退76302/NI重试79503共3≤4，root不复跑，无新codex会话。
