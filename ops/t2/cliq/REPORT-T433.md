[ESCALATE] T433 T422首轮只收离线组件，不认生产sender完成；T434 luna xhigh第2次已实际起1941。

- 原177SHA全核0差、5基线SHA同原件、实际16tests根复跑退出0(原失败首轮12/16保留)；根复跑只新增保留的测试目录，原177文件复核仍0差。
- 原代码1130行，但只有OfflineHarness/OfflineRpcAdapter/LoopbackSubmitAdapter，history只接受synthetic字符串，LIVE_SIGNER_IMPLEMENTED恒False；8前置全真也永久不可构造live signer，真实host账本历史导入/arb schema未实现。作者已披露，不伪称生产ready。
- 根合成反例：日已花3e14、美元换算批准日帽4e14、新费2e14，budget_ceiling仍过(只比较新费与整个4e14帽，未扣当日已花)；实际需拒5e14>4e14。另签名异常error_detail=str(exc)有敏感信息外泄风险。
- R2 scope：修日剩余帽及未知预留；把现组件接真实可装配的RPC/既审签发/历史账本/回执adapter与同CLI readonly，缺真实批准文件继续拒，不能仅把fixedFalse翻True或伪造前置；所有测试合成key+127假服务，0真key/0生产写/0发送。
- SMOKE冻结候选、seq4 UNKNOWN与用户A/B等待均不碰。r2_sender/合约/runtime不改，新增arb历史/schema仅独立候选提案实现，生产创建/迁移仍待未来用户授权和一级审；不扩D2–D4/尾延迟矩阵。
- gpt-6-luna/xhigh档2第2次 actual1941；spec /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T434-MINIMAL-SENDER-PRODUCTION-ADAPTER-AND-CAP-R2-20261016T092930Z.md SHAc30639bded85d70389710f22407d07369f9c71791c334275a9ed7a19a0cc79cc；ROOT/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t434-minimal-sender-r2-20261016T092930Z/evidence-20261016T092930Z；20min+退出守护齐，同题再不达标停报一级，不第三轮。
- 金额草稿NOT_READY，$2/$1批准wei终值仍待定。T428v3审定190ef2ae等用户本人t2选A/B并贴，不据旧T420再发。
