[ESCALATE] T111 2026-10-14T16:32:01.025198+00:00 按一级16:35Z裁决新建K1原文R2，交终审

- 新原文 `ops/c2/gen/S1-PROBE-LITE-K1-USER-AUTH-TEXT-R2.md`；旧原文原字节保留（SHA44572ccd…），本次不覆盖、不删除、不改冻结源或stage、不发RPC、不载key、不签发。
- 唯一实质变更：删t2额外第一步 --dry-run --key-file段及对应CLI。execute本身已在第二auth后、baseline/intent前载文本key并比owner；保留已有闸，不再多耗16请求。前言同步改为execute intent前核key，未声称root已经核key。
- 预算改为163启动→签前16余147，可在≥142时再启动1次；第二次完整签前后余131，发送/轮询/canonical最多62后余≥69；首次直接发送余≥85。原300总额、used137锚、启动142、签82、费用/pins/目标/expiry/重跑类别与次数上限全不变。以上算式已由脚本重算，比较其它7条授权段落逐字一致。
- 新授权JSON `USER-AUTH-ENVELOPE-DRAFT-R2.json`，仅删key_check_first字段，其余逐键一致；SHA `ca26b97cd21621345bac813b5b442fbce94263fb35b2d56d9598df0161bd9aff`。旧JSON SHAecf20b68…原样保留。原文只同步引用新文件和实际SHA。JSON本身不是用户批准。
- root实核作者源仍SHA7e2a0172完整值；一级本轮独立SSH确认stage7e2/manifest5500/R5137/新GAS未建，沿用T110真dry与39独立+16回归证据，无需再耗预飞。0新增RPC；不用推断预算抬升/重置。
- diff与机械核验：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-k1-root-stage-_2u2m2jl/AUTH-TEXT-R2.diff`及`AUTH-TEXT-R2-CHECK.json`；原文SHA `1025df8d8182d4a9d8aabcd6959ce3f050b39e54b8e4ed079f441e27c4de803f`。事实、冻结f422/7e2/5500、旧intent186878d3、新K1账、期限UTC10/14 23:59全不变。
- 请求一级终审修订文件；二级不开批，用户尚等修订版。RH优先，S0/U26D/observer不动，无新三级执行器。
