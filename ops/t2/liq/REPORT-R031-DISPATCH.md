[DONE] R031 第二次 luna medium 45min返修已派
实际派发时间：2026-10-09 23:08:16Z（一级指令标题23:10Z）；硬截止约23:52Z。
执行器：/root/r031_feed_provider，gpt-6-luna / medium；独立树wt-liq-r031-feed-provider，branch liq/r031-feed-provider。
基线9f8216340e1f110693c08aee31b81976e82a8aed（R030代码81a65e5f）；本线尚未合R030。
输入：已合R018 FeedWebSocketClient，SHA256 8e964bf4353785ae0f0403675d7c2fb122b45c16faf37b878608d17fe09f6f4b。
输入：R029修版6c9a7a1d decoder已复制独立树，SHA256 ce14a2cfe50d7a3499bffbf84151fffecdacd65db577af3b5f9d2a2701554a30。
工作：真实main接同进程recv→Nitro/RLP/to/calldata→可信目标池识别→send；无文件轮询/子进程/回执触发。
B4：未broadcast一律NOT_SENT_DISCARDED且不锁nonce；尝试broadcast后未知才UNKNOWN/停/不释放。
验证：fake feed注入→识别→fake双发→fakecanonical receipt的生产同路径端到端及未发送/发送后异常反例；保留原fake回归。
交付：冻结commit/clean、完整diff、runner/provider/decoder/config SHA、pytest原stdout与<=20行报告；新diff交一级审。
一级已接受阶段2结论，本轮不追加采集或重审结论。
本任务禁止真实feed/RPC/SSH/key/真钱，不执行预飞或5次触发；审过后才进入预飞→5触发→对账→20。
规格：T001/R031-FEED-PROVIDER-SPEC.md；当前新代码与测试待三级交付，不声称已完成返修。
