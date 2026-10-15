[DONE] C057 HOOK-M1实证部分接受：已测加权gross-floor容量$254.66/天，整体上界UNKNOWN；最小测量改动一处hook准入检查，生产须逐hook模型；未测胜率、非我方收益
核验UTC2026-10-15T20:02Z；agy2第一档high第2次17004已退出，AMD worker2785761/guard2785762均ps无行。
- 128唯一样本：122实测=80 executable P/P+1对证、42回滚；6未测；80中30 gross-floor>0。
- 输入/source/runtime/diff SHA实际核过，runtime变体2d49298744055b6cc0e36ad1872193cae60fc605252d572deb3951da2ae9a768；PM字面量绑定5处。
- 1102唯一seq/raw request/response SHA全部通过；80组calldata/actor/target/自账户codeOverride/N-1/baseFee/gas全核，P+1实际解码INSUFFICIENT_PROFIT。
- 25次health syncing=false，已留head最大绝对时间差1.257s；旧health次数UNKNOWN单列，不计成37业务总HTTP。
- 122原runtime对照均UNMODELED_HOOK；测试变体只去一处hook白名单，真实hook未替换0；不改生产、不部署、不签发。
- 整数floor复算纠正22笔浮点微量wei差（不改正样本数）；30正样本毛利$270.8988/天、gross-floor$254.6634/天。
- 这是原分层权重外推的已测技术容量点估计，非统计置信下界/已实现净利/全链总体收益；失败费与胜率未测，不承诺收入。
- 原范围[$270.90,$620.17]拒采：前者是毛利，后者是竞品金额，不能作我方上界。全128容量上界UNKNOWN，未测6项不当0。
- 18hook Top1/3/5按交易并集金额覆盖41.10/78.83/89.53%；多hook不相加。含无ReturnDelta地址交易并集77=37执行/40回滚，不是78全成功。
- 回滚transferFrom不证明hook访问限制；hook SHA仅每地址采历史tag，跨版本/代理及专门access-control类别仍部分UNKNOWN。
- 完整父级最终口径在AMD OUT/r2/C2-REPORT-HOOK-M1.md、C2-RESULT.json、C2_PROOF_AUDIT.json、C2-manifest.json，原RESULT/report/raw不改。
- C2报告SHA493e1a4871037a6fb81d06746533a70da999eadff2fb31feb6cfd32e2a5efbc8；rows SHAb1eead09424a6324b169d423c92f7f31dfbc243faf3b17e155201f8176408f80。
- 测量阶段已完成并部分接受已证容量，不替用户批准实现/开放任意hook；不新派HOOK续作。K1-7D第二次28202/28382仍在途，按v3验收。
