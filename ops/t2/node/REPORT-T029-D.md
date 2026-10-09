[DONE] T029-D启动包离线草案已同步staging e与TTL候选；静态验证exit0，不部署/启动

用户20:04Z要求验收后自提，本线已验收结束产物并派AGY gemini-3.8-flash-medium标准绝对agy-cpa入口前台40min。实际CLI0（session13252）。新交付目录ops/t2/node/T029-startup-draft-refresh/output/：STARTUP_PACKAGE_CHANGESET_CN.md、draft-manifest.json、REVISION_CN.md、commands.log、actual_verification_results.json、实际静态验证脚本均在盘。旧T029草案未改，源码工作树未改，没有代码/构建/测试/Node操作。

正式int6-pre仍2bcadb23293ddf5838fee8be54d656e2a3e5be71；逐条TTL/status独占候选516a697aa59d8bf63178d06748d2fabefc1958db仍待主脑复审、未合正式分支/未Linux门/未部署。5406a97f与5b0988f4是离线测试后继，不被写成已批准生产基线；T023c保持预留。新binary模板只引用最终APPROVED_SOURCE_SHA，actual binary_sha=null/Linux_gate=NOT_RUN/ready=false，不使用旧2bc二进制替代TTL候选。

草案统一e缓存staging路径与拟部署路径，固定SHA817363d0ef468637afdb851c3664a1be7f28b0bcc58aa0d813c660c139c0b538、1517条/444slots/595826B，拟复制需另获部署批准，目前未复制。T015 go:57 TAX_CACHE_FILE、:32/:36 DRY文字、:491 fileset、:550 TTL path，及提案formal manifest逐条列旧c→拟e，不执行替换。当前值仍c，父rg抽查真实源码57/550确认。计划01Z TTL56999s只预测，启动实时重算TTL/剩余额度，不沿用历史173/174。5token缺键与9非零税仍拒交易，非零税样本300bps不推广到全部9条。

广播开关仅真实--broadcast-config，不传则默认关；观察接口存在但生产runner只Sender::new(...,None)，没有with_observer生产接入或CLI，草案标待开发，不杜撰flag。ACK、governor/ledger、nonce、STOP/P4/window门不提出放宽/重置。密钥只用文件/环境变量名称，无读取/打印值。

AGY静态脚本实际exit0、核心5/5：JSON/源码SHA与clean/cacheSHA与bytes/旧草案hash不变/草案flags约束。父核两WT status空、runner Sender::new/旧go关键行、脚本末段判据变量拼装，manifest新模板一致。静态5项是草案检查，不是Linux gate/生产go DRYRUN；保护门检查部分来自草案字段，不冒称运行时闸门已实跑。未重复之前全套或兼容性测试。

首稿binary模板写死旧2bc且将300样本泛化，父已提出PARENT_REVIEW_PENDING_CN.md；AGY同轮修正，最终manifest使用/data/p4r2_<APPROVED_SOURCE_SHA>/bin/rh-engine与binary_sha null。主脑后续可据新草案审批TTL候选/最终源码、安排Node门、批准复制e和更新正式输入；本任务不执行这些动作，不给启动命令或start-ready声明。
