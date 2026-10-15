[ESCALATE] G2 T236组件部分验收，阶段A未完成；合成签名原文输出偏差单列
- 22270于18:32:27.625Z自然exit0；实际工程只AMD /data2/liq-g2-stage-a-macctl-20261015T181300Z，nice10/offline/-j2。
- 根核manifest8349198ff217b3554c71a7d9332a019d5917a97268a20f2c395d9bba3f2eec17，52件源/二进制/原日志SHA全同；ROOT-T244-G2-PARTIAL-20261015T183800Z.json留原验收摘要。
- 原release stdout7passed/20filtered/0failed；原build exit0、RSS513336KiB。实际1事件回放span1.458ms、cache miss0、slot3/3；24fixture仅输入预检，不是24回放。
- 独立IPC3条p50 0.182ms；Python测试key签名1000次p50 4.020ms，固定R2FileSigner正确SIGNER_ADDRESS_MISMATCH。它们与Rust单事件不是同一时间域，不相加冒充整链。
- 缺常驻worker/真实feed封包/至少20事件/同事件整链，故G2阶段A未完成；只覆盖1条验证路线，不代表可营利。
- 作者自报首次冻结M4 CLI把合成signed-envelope/calldata hex写入out/m4-prefix-88101572-001.json与.stdout。未用生产key或网络；原件保留，不删除/转写原文字节。
- 后续源副本移除字段，新安全版另路径重跑；根核最终二进制d2ff89bc45056fc6ff5576ccf05d4f90a9bf83b53ead8bd4521594a2144308ee及日志SHA，不将修后合格抵销既有偏差。
- 最新18:31全Rust令已取代旧Python桥范围；不继续投入旧桥，T243增量规格待一级审，现无新执行器。
