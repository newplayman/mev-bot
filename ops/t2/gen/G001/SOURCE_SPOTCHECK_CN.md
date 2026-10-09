# G-001 源码独立抽查（2026-10-09 10:01Z）
- eth.blockscout.com/api/v2/smart-contracts/0x9B4655239E91dc9E1f7599bB88FBA41B4542de5B 独立curl重取成功。
- 实际输出：name=MetaOracleDeviationTimelock verified=True source_matches=True。
- 证据：外置gen/modt/source_spotcheck_20261009_1000.json；与source/MetaOracleDeviationTimelock.sol逐字比较。
- 源码117—134：getDeviation=abs(primary-backup)*1e18/backup；backup=0有明确分支。
- 源码143—150：challenge设置challengeExpiresAt=block.timestamp+challengeTimelockDuration。
- 源码174—182：必须调用acceptChallenge，且到期并仍isDeviant，才改currentOracle；非到期自动切换。
- 源码153—161：偏离消失时可revokeChallenge清零期限。
- 仅确认该实现语义；所有市场实例对应关系/各实例时间锁/实时状态仍待三级交付。
